"""What Rockbox and iTunes keep on the iPod: version, settings, library, last song."""
import collections
import os
import struct
from dataclasses import dataclass, field

TAGCACHE_MAGIC = 0x54434810
TAG_COUNT = 23
ARTIST, ALBUM, TITLE, ALBUM_ARTIST, CANONICAL_ARTIST, LENGTH = 0, 1, 3, 7, 12, 14
FILENAME = 4
DELETED = 0x0001  # flag: the song is gone, the entry stays until the next rebuild
UNTAGGED = "<Untagged>"


@dataclass
class Info:
    version: str = ""
    target: str = ""
    memory_mb: int = 0
    features: set = field(default_factory=set)
    theme: str = ""


@dataclass
class Library:
    songs: int = 0
    albums: int = 0
    artists: int = 0
    seconds: int = 0
    top_artists: list = field(default_factory=list)  # (name, songs)


def _lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return []


def _pairs(path):
    return {k.strip().lower(): v.strip() for k, sep, v in (line.partition(":") for line in _lines(path)) if sep}


def info(root):
    """Info about the installed Rockbox, or None without one."""
    base = os.path.join(root, ".rockbox")
    about = _pairs(os.path.join(base, "rockbox-info.txt"))
    if not about.get("version"):
        return None
    wps = _pairs(os.path.join(base, "config.cfg")).get("wps", "")
    return Info(
        version=about["version"],
        target=about.get("target", ""),
        memory_mb=int(about["memory"]) if about.get("memory", "").isdigit() else 0,
        features=set(about.get("features", "").split(":")) - {""},
        theme=os.path.splitext(os.path.basename(wps))[0].replace("_", " ") if wps not in ("", "-") else "",
    )


class _Tags:
    """One tag file of the database: a position in it -> the text stored there."""

    def __init__(self, base, tag):
        with open(os.path.join(base, f"database_{tag}.tcd"), "rb") as f:
            self.data = f.read()
        if struct.unpack_from("<I", self.data)[0] != TAGCACHE_MAGIC:
            raise ValueError("unknown database version")

    def text(self, seek):
        length = struct.unpack_from("<i", self.data, seek)[0]
        return self.data[seek + 8:seek + 8 + length].split(b"\0", 1)[0].decode("utf-8", "replace")


def library(root):
    """Totals from Rockbox's database (much faster than reading every song), or None."""
    base = os.path.join(root, ".rockbox")
    try:
        with open(os.path.join(base, "database_idx.tcd"), "rb") as f:
            data = f.read()
        magic, _size, count = struct.unpack_from("<Iii", data)
        if magic != TAGCACHE_MAGIC or count <= 0:
            return None
        width = (TAG_COUNT + 1) * 4
        rows = [struct.unpack_from(f"<{TAG_COUNT + 1}i", data, 24 + i * width) for i in range(count)]
        rows = [r for r in rows if not r[TAG_COUNT] & DELETED]
        artists = _Tags(base, CANONICAL_ARTIST)
        names = collections.Counter(r[CANONICAL_ARTIST] for r in rows)
        top = [(artists.text(seek), n) for seek, n in names.most_common(6)]
        return Library(
            songs=len(rows),
            # same title by another artist is another album
            albums=len({(r[ALBUM], r[ALBUM_ARTIST]) for r in rows}),
            artists=len(names),
            seconds=sum(r[LENGTH] for r in rows) // 1000,
            top_artists=[(name, n) for name, n in top if name != UNTAGGED][:5],
        )
    except (OSError, ValueError, struct.error):
        return None


def _playlist(root):
    """The current playlist, rebuilt from the changes Rockbox logged to it."""
    songs = []
    for line in _lines(os.path.join(root, ".rockbox", ".playlist_control")):
        kind = line[:2]
        if kind in ("A:", "Q:"):
            _, position, _, path = line.split(":", 3)
            position = int(position)
            songs.insert(position if position >= 0 else len(songs), path)
        elif kind == "D:":
            del songs[int(line[2:])]
        elif kind in ("S:", "U:", "C:") or (kind == "P:" and line.split(":", 3)[3]):
            return []  # shuffled by the player, or from a playlist file: the order isn't in here
    return songs


def _checksum(text):
    """CRC-32 the way Rockbox does it: most significant bit first, not inverted at the end."""
    crc = 0xFFFFFFFF
    for byte in text.encode():
        crc ^= byte << 24
        for _ in range(8):
            crc = (crc << 1 ^ (0x04C11DB7 if crc & 0x80000000 else 0)) & 0xFFFFFFFF
    return crc


def last_song(root):
    """(title, artist) of the song Rockbox would resume, or None."""
    resume = _pairs(os.path.join(root, ".rockbox", ".resume.cfg"))
    try:
        index, crc = int(resume["idx"]), int(resume["crc"]) & 0xFFFFFFFF
        if index < 0:
            return None
        path = _playlist(root)[index].replace("/<HDD0>", "", 1)
    except (KeyError, ValueError, IndexError):
        return None
    if _checksum(path) != crc:
        return None  # the playlist has changed in a way that isn't followed here
    try:
        return _tags_of(root, path)
    except (OSError, ValueError, struct.error, IndexError):
        pass
    name = os.path.splitext(os.path.basename(path))[0]
    artist, sep, title = name.partition(" - ")
    return (title, artist) if sep else (name, "")


def _tags_of(root, path):
    base = os.path.join(root, ".rockbox")
    files = _Tags(base, FILENAME)
    with open(os.path.join(base, "database_idx.tcd"), "rb") as f:
        data = f.read()
    width = (TAG_COUNT + 1) * 4
    for offset in range(24, len(data) - width + 1, width):
        row = struct.unpack_from(f"<{TAG_COUNT + 1}i", data, offset)
        if files.text(row[FILENAME]).replace("/<HDD0>", "", 1) == path:
            return _Tags(base, TITLE).text(row[TITLE]), _Tags(base, ARTIST).text(row[ARTIST])
    raise ValueError("not in the database")


NAME = ".rockbox/playername.txt"


def own_name(root):
    """The name given in this app. Rockbox makes the file too, with only "Rockbox!" in it."""
    name = " ".join("".join(_lines(os.path.join(root, NAME))[:1]).split())
    return "" if name == "Rockbox!" else name[:60]


def ipod_name(root):
    """The name given to the iPod here or in iTunes, where it is the title of its main playlist."""
    if own_name(root):
        return own_name(root)
    try:
        with open(os.path.join(root, "iPod_Control", "iTunes", "iTunesDB"), "rb") as f:
            data = f.read()
    except OSError:
        return ""
    playlist = data.find(b"mhyp")
    entry = data.find(b"mhod", playlist)
    while 0 <= playlist < entry:
        try:
            if struct.unpack_from("<I", data, entry + 12)[0] == 1:  # type 1: a title
                length = struct.unpack_from("<I", data, entry + 28)[0]
                return data[entry + 40:entry + 40 + length].decode("utf-16-le", "replace").strip()
        except struct.error:
            return ""
        entry = data.find(b"mhod", entry + 4)
    return ""


def songs(root):
    """(path from the top of the iPod, artist, title, album, seconds) of the songs in Rockbox's database."""
    base = os.path.join(root, ".rockbox")
    try:
        with open(os.path.join(base, "database_idx.tcd"), "rb") as f:
            data = f.read()
        if struct.unpack_from("<I", data)[0] != TAGCACHE_MAGIC:
            return
        files, artists, titles, albums = (_Tags(base, tag) for tag in (FILENAME, ARTIST, TITLE, ALBUM))
        width = (TAG_COUNT + 1) * 4
        for offset in range(24, len(data) - width + 1, width):
            row = struct.unpack_from(f"<{TAG_COUNT + 1}i", data, offset)
            if row[TAG_COUNT] & DELETED:
                continue
            names = [tags.text(row[tag]) for tags, tag in ((artists, ARTIST), (titles, TITLE), (albums, ALBUM))]
            path = files.text(row[FILENAME]).replace("/<HDD0>", "", 1).lstrip("/")
            yield (path, *("" if n == UNTAGGED else n for n in names), row[LENGTH] / 1000)
    except (OSError, ValueError, struct.error):
        return
