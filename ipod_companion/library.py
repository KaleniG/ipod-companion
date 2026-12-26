"""The songs on the iPod, one by one, with what is known about each."""
import json
import os
import re
import unicodedata
from dataclasses import dataclass

from . import rockbox

TEMPORARY = "Temporary"     # the folder of songs that are only being tried
SKIPPED = ("ipod_control",)  # Apple's own library, which only Apple's software may change

SYNCED, ELSEWHERE, UPLOADED, TEMP = "synced", "elsewhere", "uploaded", "temporary"


@dataclass
class Song:
    path: str               # from the top of the iPod
    title: str
    artist: str = ""
    album: str = ""
    seconds: float = 0
    size: int = 0
    added: float = 0        # when it was copied, in seconds since 1970
    kind: str = UPLOADED

    @property
    def id(self):
        return identity(self.title, self.artist, self.album, self.seconds)

    @property
    def format(self):
        return os.path.splitext(self.path)[1][1:].upper()


def same(text):
    # signs count: "What" and "What?" can be two songs
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def identity(title, artist, album, seconds):
    """Tells a song from others wherever it is stored, also after it was deleted and copied again."""
    return [title, artist, album, round(seconds)]


def key(song_id):
    return tuple(same(text) for text in song_id[:3])


def is_same(one, other):
    return key(one) == key(other) and (not one[3] or not other[3] or abs(one[3] - other[3]) <= 2)


def is_temporary(path):
    return path.lower().startswith(TEMPORARY.lower() + "/")


def is_song(path):
    """Whether an audio file belongs in the list: not the ones in hidden folders or Apple's."""
    top = path.split("/")[0].lower()
    return top not in SKIPPED and not any(part.startswith(".") for part in path.split("/"))


# ---- reading

def _cache_file(ipod):
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "ipod-companion", f"songs-{ipod}.json")


def _cache(ipod):
    """path -> [size, time, title, artist, album, seconds], of songs that Rockbox hasn't listed yet"""
    try:
        with open(_cache_file(ipod), encoding="utf-8") as f:
            return {str(k): v for k, v in json.load(f).items() if len(v) == 6}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def _save_cache(ipod, cache):
    path = _cache_file(ipod)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".part", "w", encoding="utf-8") as f:
            json.dump(cache, f)
        os.replace(path + ".part", path)
    except OSError:
        pass  # they are read again then


def remember(root, ipod, tags):
    """Note the songs that were just copied, so they needn't be read back. tags: path -> (title, artist, album, seconds)"""
    cache = _cache(ipod)
    for path, known in tags.items():
        try:
            stat = os.stat(os.path.join(root, path))
        except OSError:
            continue
        cache[path] = [stat.st_size, stat.st_mtime, *known]
    if tags:
        _save_cache(ipod, cache)


def read(root, files, ipod, cancelled=lambda: False):
    """Every song. files: (path, size, time) of the audio files. Tags come from Rockbox's database if it has them."""
    from .music import MusicError, read_tags  # it needs this module too
    cache, known = _cache(ipod), {}
    listed = {path.lower(): rest for path, *rest in rockbox.songs(root)}
    try:
        listed_at = os.path.getmtime(os.path.join(root, ".rockbox", "database_idx.tcd"))
    except OSError:
        listed_at = 0
    songs = []
    for path, size, added in files:
        if cancelled():
            return songs
        if not is_song(path):
            continue
        noted = cache.get(path)
        row = listed.get(path.lower())
        if noted and noted[:2] == [size, added]:
            title, artist, album, seconds = noted[2:]
            known[path] = noted
        elif row and added <= listed_at:
            artist, title, album, seconds = row
        else:
            try:
                tags = read_tags(os.path.join(root, path))[0]
                title, artist, album, seconds = tags.title, tags.artist, tags.album, tags.seconds
            except (MusicError, OSError):
                title, artist, album, seconds = "", "", "", 0
            known[path] = [size, added, title, artist, album, seconds]
        songs.append(Song(path, title or os.path.splitext(os.path.basename(path))[0], artist, album, seconds, size, added,
                          TEMP if is_temporary(path) else UPLOADED))
    if known != cache:
        _save_cache(ipod, known)
    return songs


def set_kinds(songs, synced, elsewhere):
    """synced: paths this computer syncs (lowercase). elsewhere: tells whether another one does"""
    for song in songs:
        song.kind = (TEMP if is_temporary(song.path) else SYNCED if song.path.lower() in synced
                     else ELSEWHERE if elsewhere(song.path) else UPLOADED)


# ---- songs that are alike

_BRACKETS = re.compile(r"[(\[{【（「『〔<][^)\]}】）」』〕>]*[)\]}】）」』〕>]")
_PART = re.compile(r"\b(part|pt|vol|volume|chapter|act|episode|ep|no|movement|mvt)\b\.?\s*([\divx]+|one|two|three|four|five)\b", re.I)
_VERSION = re.compile(r"\s+[-–—~]\s+[^-–—~]*\b(remaster(ed)?|version|ver|edit|live|mix|remix|acoustic|instrumental|demo|"
                      r"cover|session|unplugged|karaoke|off vocal|inst|reprise|extended|mono|stereo)\b.*$", re.I)
_LAST_WORD = re.compile(r"\s+(instrumental|acoustic|remix|remastered|live|demo|inst\.?|off vocal)$", re.I)
_GUEST = re.compile(r"\s+(feat|ft|featuring)\b\.?.*$", re.I)
_ARTISTS = re.compile(r"\s*(?:[,;/&×、+]|\b(?:feat|ft|featuring|with|and|vs|x)\b\.?)\s*", re.I)


def _letters(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\W_]+", "", text) or same(text)


def base_title(title):
    """The title without what tells versions apart: "Song (Acoustic)", "Song - 2011 Remaster" and "Song" are one."""
    text = _BRACKETS.sub(lambda m: m[0] if _PART.search(m[0]) else " ", title)
    text = _LAST_WORD.sub("", _VERSION.sub("", _GUEST.sub("", text)).strip())
    return _letters(text) if text.strip() else _letters(title)


def artists(text):
    """Everyone who takes part: "A & B" and "A feat. B" are the same two."""
    text = _BRACKETS.sub(lambda m: "," + m[0][1:-1], text)
    return {_letters(name) for name in _ARTISTS.split(text) if name.strip()} | {_letters(text)}


def similar(songs):
    """Pairs of songs that could be the same one, or versions of it."""
    groups = {}
    for song in songs:
        groups.setdefault(base_title(song.title), []).append(song)
    pairs = []
    for group in groups.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda s: (len(s.title), s.path))  # the plain one first
        people = [artists(s.artist) if s.artist else set() for s in group]
        seen = []  # one of each: copies with the same tags are only compared with the first of them
        for i, one in enumerate(group):
            copy_of = next((j for j in seen if is_same(group[j].id, one.id)), None)
            if copy_of is not None:
                pairs += [(group[copy_of], one)] if people[i] else []
                continue
            pairs += [(group[j], one) for j in seen if people[i] & people[j]]
            seen.append(i)
    return sorted(pairs, key=lambda p: (same(p[0].artist), same(p[0].title), p[0].path, p[1].path))
