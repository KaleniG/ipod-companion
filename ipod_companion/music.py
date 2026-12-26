"""Getting music ready for an iPod with Rockbox, and copying it there.

Grown out of ipod-sc. Songs are prepared one at a time on the computer, so the
originals are never changed and a large library needs no room for a second copy.

What Rockbox needs, from its source:
- covers have to be baseline JPEG: it can't show progressive ones or PNG
- a path has at most 260 bytes, with the name of the disk in it
- the disk is FAT32, which knows no < > : " / \\ | ? * and ignores upper and lower case
"""
import base64
import errno
import filecmp
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, field

import mutagen
import mutagen.flac
import mutagen.id3
import mutagen.mp3
import mutagen.mp4
from PIL import Image, ImageChops, ImageOps

from . import playlists, rockbox
from .choices import Choices
from .disk import PART, open_disk, writing
from .library import TEMPORARY, identity, is_temporary, same
from .themes import change_settings, current_settings, offer_restart, sync, write_file

# what Rockbox plays; only the first ones have tags and covers handled here
TAGGED = {"flac", "m4a", "m4b", "mp3", "ogg", "oga", "opus"}
PLAYABLE = TAGGED | {"aac", "ac3", "aif", "aiff", "ape", "mp2", "mpc", "spx", "tta", "wav", "wma", "wv"}
PROTECTED = {"m4p"}
UNPLAYABLE = {"dff", "dsf", "mka", "mqa", "weba"}
IMAGES = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
COVER_NAMES = ("cover", "folder", "front", "album", "albumart")

LONGEST_PATH = 240      # bytes, from the top of the iPod; leaves room for "/<HDD0>" and Rockbox's additions
LONGEST_NAME = 120      # bytes of one folder or file
MERGED = "merged"       # in an entry: another song stands for this one, see choices
AUTO_UPDATE = "tagcache_autoupdate"    # Rockbox's setting to look for new songs when it starts
Image.MAX_IMAGE_PIXELS = 100_000_000


class MusicError(Exception):
    """Something to tell the user."""


class Full(MusicError):
    pass


class Cancelled(Exception):
    pass


class LeftOut(Exception):
    """The song was deleted from the iPod, and a sync doesn't bring it back."""


@dataclass
class Options:
    cover_size: int = 320           # pixels; 0 leaves covers as they are when Rockbox can show them
    smaller: bool = False           # high-resolution songs to 16 bit and at most 48 kHz
    replace: bool = False           # songs that are already on the iPod

    @classmethod
    def parse(cls, saved):
        return cls(**{k: type(v)(saved.get(k, v)) for k, v in vars(cls()).items()})

    @classmethod
    def load(cls, path):
        """What version 0.3 saved."""
        try:
            with open(path, encoding="utf-8") as f:
                return cls.parse(json.load(f))
        except (OSError, ValueError, TypeError, AttributeError):
            return cls()


@dataclass
class Result:
    added: list = field(default_factory=list)       # paths on the iPod, from its top
    replaced: list = field(default_factory=list)
    present: list = field(default_factory=list)     # names of songs that were already there
    problems: list = field(default_factory=list)    # (name, why)
    without_cover: int = 0
    converted: int = 0
    covers: list = field(default_factory=list)      # cover files that were made
    cancelled: bool = False
    lost: bool = False                              # the iPod was pulled out
    tags: dict = field(default_factory=dict)        # song on the iPod -> (title, artist, album, seconds)
    promoted: list = field(default_factory=list)    # names of songs that were temporary until now
    left_out: list = field(default_factory=list)    # names of songs that were deleted and don't come back
    brought_back: list = field(default_factory=list)  # deleted songs that were uploaded by hand again
    entries: dict = field(default_factory=dict)     # file on the computer -> its entry, see entry()
    # only when syncing
    unchanged: int = 0
    outdated: list = field(default_factory=list)    # names of songs that changed, but nothing is to be replaced
    missing: list = field(default_factory=list)     # folders that aren't there or have no music
    moved: dict = field(default_factory=dict)       # songs whose tags changed: where they were -> where they are now
    gone: dict = field(default_factory=dict)        # file that was on the computer -> the song on the iPod


# ---- names

def clean(name):
    """A name the iPod can store. "AC/DC" becomes "AC_DC", "What?" becomes "What"."""
    name = unicodedata.normalize("NFC", name)
    out = []
    for i, c in enumerate(name):
        if c not in '<>:"/\\|?*' and unicodedata.category(c) not in ("Cc", "Cs"):
            out.append(c)
        elif 0 < i < len(name) - 1 and not name[i - 1].isspace() and not name[i + 1].isspace():
            out.append("_")
    return " ".join("".join(out).split()).strip(" .")


def shorten(name, limit):
    """At most limit bytes, without cutting a letter in half."""
    return name.encode()[:limit].decode("utf-8", "ignore").rstrip(" .")


def _fit(folders, stem, extension):
    """A path from the parts, short enough for Rockbox."""
    folders = [shorten(f, LONGEST_NAME) or "_" for f in folders]
    stem = shorten(stem, LONGEST_NAME) or "_"
    while len("/".join([*folders, stem + extension]).encode()) > LONGEST_PATH:
        parts = [*folders, stem]
        longest = max(range(len(parts)), key=lambda i: len(parts[i].encode()))
        if len(parts[longest].encode()) <= 8:
            raise MusicError("it is in too many folders")
        parts[longest] = shorten(parts[longest], len(parts[longest].encode()) - 4) or "_"
        folders, stem = parts[:-1], parts[-1]
    return "/".join([*folders, stem + extension])


# ---- songs

@dataclass
class Tags:
    title: str = ""
    artist: str = ""
    album_artist: str = ""
    album: str = ""
    track: int = 0
    disc: int = 0
    discs: int = 0
    compilation: bool = False
    seconds: float = 0
    rate: int = 0
    bits: int = 0


def _number(text):
    match = re.match(r"\s*(\d+)(?:\s*/\s*(\d+))?", str(text))
    return (int(match[1]), int(match[2] or 0)) if match else (0, 0)


def read_tags(path):
    """(Tags, the open mutagen file or None)"""
    try:
        song = mutagen.File(path)
    except Exception as e:  # mutagen lets some errors of damaged files through
        raise MusicError("the file is damaged") from e
    if song is None:
        return Tags(), None
    info = song.info
    tags = Tags(seconds=getattr(info, "length", 0) or 0, rate=getattr(info, "sample_rate", 0) or 0,
                bits=getattr(info, "bits_per_sample", 0) or 0)
    if isinstance(song, mutagen.mp4.MP4):
        def get(key):
            return str((song.tags or {}).get(key, [""])[0] or "")
        tags.title, tags.artist, tags.album_artist, tags.album = map(get, ("\xa9nam", "\xa9ART", "aART", "\xa9alb"))
        tags.track = ((song.tags or {}).get("trkn") or [(0, 0)])[0][0]
        tags.disc, tags.discs = ((song.tags or {}).get("disk") or [(0, 0)])[0]
        tags.compilation = bool((song.tags or {}).get("cpil"))
        return tags, song
    if isinstance(song.tags, mutagen.id3.ID3):
        def get(key):
            frame = song.tags.get(key)
            return str(frame.text[0]) if frame and getattr(frame, "text", None) else ""
        names = ("TIT2", "TPE1", "TPE2", "TALB", "TRCK", "TPOS", "TCMP")
    else:
        found = {}
        for key in song.tags.keys() if song.tags else ():
            value = song.tags[key]
            found[str(key).lower()] = str((value[0] if value else "") if isinstance(value, list) else value)
        found.setdefault("albumartist", found.get("album artist", ""))

        def get(key):
            return found.get(key, "")
        names = ("title", "artist", "albumartist", "album", "tracknumber", "discnumber", "compilation")
    tags.title, tags.artist, tags.album_artist, tags.album, track, disc, compilation = map(get, names)
    tags.track = _number(track)[0]
    tags.disc, tags.discs = _number(disc)
    tags.compilation = compilation.strip() in ("1", "true", "True")
    return tags, song


def _embedded(song):
    """(the front cover in a song or its first picture, whether Rockbox finds it there)"""
    if isinstance(song, mutagen.mp4.MP4):
        covers = (song.tags or {}).get("covr") or []
        return (bytes(covers[0]), len(covers) == 1 and covers[0].imageformat == covers[0].FORMAT_JPEG) if covers else (None, False)
    pictures = []
    if isinstance(song, mutagen.flac.FLAC):
        pictures = song.pictures
    elif isinstance(getattr(song, "tags", None), mutagen.id3.ID3):
        pictures = song.tags.getall("APIC")
    elif song is not None and song.tags and "metadata_block_picture" in song.tags:
        for text in song.tags["metadata_block_picture"]:
            try:
                pictures.append(mutagen.flac.Picture(base64.b64decode(text)))
            except Exception:  # a damaged one is no picture
                continue
    if not pictures:
        return None, False
    front = ([p for p in pictures if p.type == 3] or pictures)[0]
    return front.data, len(pictures) == 1 and front.mime == "image/jpeg"


def make_cover(data, size):
    """A baseline JPEG of at most size pixels, the same bytes if they already are one, None if unreadable."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            fits = not size or max(image.size) <= size
            # Rockbox's decoder knows at most 2 x 2 subsampling
            simple = image.format == "JPEG" and image.mode in ("RGB", "L") and not image.info.get("progressive") \
                and all(max(layer[1:3]) <= 2 for layer in image.layer)
            if simple and fits:
                image.load()  # a damaged one is made again, or refused
                return data
            image = ImageOps.exif_transpose(image)
            if image.mode in ("RGBA", "LA", "PA", "P"):
                image = image.convert("RGBA")
                paper = Image.new("RGBA", image.size, "white")
                image = Image.alpha_composite(paper, image)
            image = image.convert("RGB")
            image.thumbnail((size or 1000, size or 1000), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            image.save(out, "JPEG", quality=90, optimize=True, progressive=False, subsampling="4:2:0")
            return out.getvalue()
    except Exception:  # Pillow raises many kinds
        return None


def _alike(one, other):
    """Whether two covers show the same, whatever their size and quality."""
    if one == other:
        return True
    try:
        small = []
        for data in (one, other):
            with Image.open(io.BytesIO(data)) as image:
                small.append(image.convert("RGB").resize((16, 16), Image.Resampling.BOX))
    except Exception:  # Pillow raises many kinds
        return False
    difference = ImageChops.difference(*small).tobytes()
    return sum(difference) / len(difference) < 6 and max(difference) < 60


def _set_cover(song, jpeg):
    """Put the cover in the song as its only picture. The file isn't saved yet."""
    if isinstance(song, mutagen.mp4.MP4):
        if song.tags is None:
            song.add_tags()
        song.tags["covr"] = [mutagen.mp4.MP4Cover(jpeg, mutagen.mp4.MP4Cover.FORMAT_JPEG)]
        return True
    with Image.open(io.BytesIO(jpeg)) as image:
        width, height = image.size
    if isinstance(song, mutagen.flac.FLAC):
        picture = mutagen.flac.Picture()
        picture.type, picture.mime, picture.data = 3, "image/jpeg", jpeg
        picture.width, picture.height, picture.depth = width, height, 24
        song.clear_pictures()
        song.add_picture(picture)
        return True
    if isinstance(song, mutagen.mp3.MP3) and song.tags is None:
        song.add_tags()
    if isinstance(getattr(song, "tags", None), mutagen.id3.ID3):
        song.tags.delall("APIC")
        song.tags.add(mutagen.id3.APIC(encoding=0, mime="image/jpeg", type=3, desc="", data=jpeg))
        return True
    return False  # Rockbox doesn't read pictures inside other kinds; they get a file


def _convert(source, tags, folder):
    """The same song with 16 bits and at most 48 kHz. Only for lossless FLAC and ALAC."""
    rate = tags.rate if tags.rate <= 48000 else 44100 if tags.rate % 44100 == 0 else 48000
    extension = os.path.splitext(source)[1].lower()
    target = os.path.join(folder, "converted" + extension)
    codec = ["-c:a", "flac", "-compression_level", "8"] if extension == ".flac" else ["-c:a", "alac"]
    sample = "s16" if extension == ".flac" else "s16p"
    run = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", source, "-map", "0:a:0", "-map_metadata", "0",
         "-af", f"aresample={rate}:osf={sample}:dither_method=triangular", *codec, target],
        capture_output=True, text=True, errors="replace")
    if run.returncode:
        raise MusicError("it couldn’t be converted: " + (run.stderr.strip().splitlines() or ["unknown error"])[-1])
    # ffmpeg renames some tags, so take them from the original
    old, new = mutagen.File(source), mutagen.File(target)
    if new.tags is None:
        new.add_tags()
    new.tags.clear()
    for key in old.tags.keys() if old.tags else ():
        new.tags[key] = old.tags[key]
    if isinstance(old, mutagen.flac.FLAC):
        for picture in old.pictures:
            new.add_picture(picture)
    new.save()
    return target


def is_high_resolution(tags, song):
    lossless = isinstance(song, mutagen.flac.FLAC) or (
        isinstance(song, mutagen.mp4.MP4) and getattr(song.info, "codec", "") == "alac")
    return lossless and (tags.bits > 16 or tags.rate > 48000)


# ---- what was dropped

@dataclass
class Source:
    path: str                   # of the file, or of the zip it is in
    relative: str               # from what was dropped
    member: str = ""            # in the zip

    @property
    def extension(self):
        return os.path.splitext(self.relative)[1][1:].lower()

    @property
    def name(self):
        return self.relative.rsplit("/", 1)[-1]


def _listing(path):
    """Every file in a dropped file, folder or zip."""
    if os.path.isdir(path):
        top = os.path.dirname(os.path.abspath(path))
        for folder, folders, names in os.walk(path):
            folders.sort()
            for name in sorted(names):
                full = os.path.join(folder, name)
                yield Source(full, os.path.relpath(full, top).replace(os.sep, "/"))
    elif path.lower().endswith(".zip"):
        try:
            with zipfile.ZipFile(path) as z:
                base = os.path.splitext(os.path.basename(path))[0]
                for info in sorted(z.infolist(), key=lambda i: i.filename):
                    parts = [p for p in info.filename.replace("\\", "/").split("/") if p not in ("", ".", "..")]
                    if parts and not info.is_dir() and "__MACOSX" not in parts:
                        # an album without a folder of its own gets one
                        yield Source(path, "/".join(parts if len(parts) > 1 else [base, *parts]), info.filename)
        except (zipfile.BadZipFile, OSError) as e:
            raise MusicError("the file is damaged") from e
    else:
        yield Source(path, os.path.basename(path))


def kind(path):
    """What was dropped: "music", "theme", or "" for neither."""
    found = ""
    try:
        for source in _listing(path):
            if source.name.startswith("._"):
                continue
            if source.extension in ("wps", "sbs", "fms") or ".rockbox" in source.relative.split("/"):
                return "theme"
            if source.extension in PLAYABLE | PROTECTED | UNPLAYABLE:
                found = "music"
            elif source.extension in ("cfg", "fnt", "zip", "tar", "gz", "tgz", "xz", "bz2"):
                found = found or "theme"  # packed once more, or only a part of one
    except (MusicError, OSError):
        pass
    return found


class _Covers:
    """Pictures lying next to the songs, for songs without one inside."""

    def __init__(self, sources):
        self.best = {}
        for source in sources:
            stem, extension = os.path.splitext(source.name.lower())
            if extension not in IMAGES or source.name.startswith("._"):
                continue
            key = self._place(source)
            rank = COVER_NAMES.index(stem) if stem in COVER_NAMES else len(COVER_NAMES)
            if key not in self.best or rank < self.best[key][0]:
                self.best[key] = (rank, source)

    @staticmethod
    def _place(source):
        return (source.path, source.relative.rpartition("/")[0]) if source.member else ("", os.path.dirname(source.path))

    def find(self, source):
        key = self._place(source)
        found = self.best.get(key)
        if not found and not source.member:  # a single song that was dropped
            folder = os.path.dirname(source.path)
            try:
                names = {n.lower(): n for n in os.listdir(folder)}
            except OSError:
                names = {}
            for stem in COVER_NAMES:
                for extension in IMAGES:
                    if stem + extension in names:
                        return _read(Source(os.path.join(folder, names[stem + extension]), ""))
        return _read(found[1]) if found else None


def _read(source):
    try:
        if source.member:
            with zipfile.ZipFile(source.path) as z:
                return z.read(source.member)
        with open(source.path, "rb") as f:
            return f.read()
    except (OSError, zipfile.BadZipFile, RuntimeError, EOFError):
        return None


def _fetch(source, target):
    """Copy a song next to our other work, out of its zip if needed."""
    try:
        if source.member:
            with zipfile.ZipFile(source.path) as z, z.open(source.member) as f, open(target, "wb") as out:
                shutil.copyfileobj(f, out, 1 << 20)
        else:
            shutil.copyfile(source.path, target)
    except (zipfile.BadZipFile, EOFError, RuntimeError, NotImplementedError) as e:
        raise MusicError("the file is damaged or protected") from e
    except OSError as e:  # on the computer, not the iPod
        raise MusicError(_why(e)) from e


# ---- the iPod

class _Library:
    """The songs that are already there: by tags from Rockbox's database, and by path."""

    def __init__(self, root, songs=None):
        """songs: from library.read(), which also knows the ones Rockbox hasn't seen yet"""
        self.root = root
        self.songs = {}
        for path, artist, title, album, seconds in (rockbox.songs(root) if songs is None else
                                                    ((s.path, s.artist, s.title, s.album, s.seconds) for s in songs)):
            self.songs.setdefault((same(artist), same(title), same(album)), []).append((path, seconds))
        self.new = set()  # added just now
        self.used = {}  # folder -> names in it, lowercase

    def find(self, tags):
        """The path of this song, or None"""
        return self.find_id(identity(tags.title, tags.artist, tags.album, tags.seconds), tags.seconds) if tags.title else None

    def find_id(self, song, exactly=None):
        title, artist, album, seconds = song
        seconds = seconds if exactly is None else exactly
        found = [path for path, length in self.songs.get((same(artist), same(title), same(album)), ())
                 if (not seconds or not length or abs(length - seconds) < 2) and self.exists(path)]
        return min(found, key=is_temporary, default=None)

    def add(self, tags, path):
        self.new.add(path)
        if tags.title:
            self.songs.setdefault((same(tags.artist), same(tags.title), same(tags.album)), []).append((path, tags.seconds))
        folder, _, name = path.rpartition("/")
        self._names(folder).add(name.lower())

    def _names(self, folder):
        if folder.lower() not in self.used:
            try:
                self.used[folder.lower()] = {n.lower() for n in os.listdir(os.path.join(self.root, folder))}
            except OSError:
                self.used[folder.lower()] = set()
        return self.used[folder.lower()]

    def forget(self, path):
        folder, _, name = path.rpartition("/")
        self._names(folder).discard(name.lower())
        self._names(folder).discard((os.path.splitext(name)[0] + ".jpg").lower())

    def exists(self, path):
        folder, _, name = path.rpartition("/")
        return name.lower() in self._names(folder)


def _destination(name, folders, tags, top):
    """(folders, name) on the iPod, before making it short enough: always by artist and album"""
    stem = os.path.splitext(name)[0]
    artist = tags.album_artist or ("Various Artists" if tags.compilation else tags.artist)
    album = tags.album
    if not artist and not album and folders:
        album = folders[-1]  # without tags, the folder says most
    title = clean(tags.title) or clean(stem)
    if tags.track and tags.album:
        disc = f"{tags.disc}-" if tags.discs > 1 or tags.disc > 1 else ""
        title = f"{disc}{tags.track:02d} {title}"
    return [top, clean(artist) or "Unknown Artist", clean(album) or "Unknown Album"], title


def _copy(root, source, path, step, cancelled):
    """Copy to another place on the iPod first, so there is never half a song in the music."""
    # everything goes through this, so that a copy that ends late never touches an iPod that
    # was pulled out and connected again at the same place meanwhile
    with open_disk(root) as disk:
        _copy_to(disk, root, source, path, step, cancelled)


def _copy_to(disk, root, source, path, step, cancelled):
    try:
        with open(source, "rb") as f, \
                open(PART, "wb", opener=lambda name, flags: os.open(name, flags, 0o644, dir_fd=disk)) as out:
            while chunk := f.read(1 << 20):
                if cancelled():
                    raise Cancelled
                out.write(chunk)
                step(len(chunk))
            out.flush()
            os.fsync(out.fileno())
        os.makedirs(os.path.dirname(os.path.join(root, path)), exist_ok=True)
        os.replace(PART, path, src_dir_fd=disk, dst_dir_fd=disk)
    except BaseException:
        try:
            os.unlink(PART, dir_fd=disk)
        except OSError:
            pass
        raise


def add(root, paths, options, progress=lambda share, name: None, cancelled=lambda: False, running=False,
        gone=lambda: False, songs=None, choices=None, temporary=False):
    """Prepare and copy everything that was dropped. Returns a Result. running: Rockbox is, in its USB mode.
    gone: whether the iPod was pulled out meanwhile, even if it is back now. songs: what is on it, from
    library.read(). temporary: only to try them, so they are stored apart from the others."""
    result = Result()
    sources = []
    for path in paths:
        if os.path.realpath(path).startswith(os.path.realpath(root) + os.sep):
            result.problems.append((os.path.basename(path), "it is already on your iPod"))
            continue
        try:
            sources += _listing(path)
        except (MusicError, OSError) as e:
            result.problems.append((os.path.basename(path), _why(e)))
    rules = _Rules(choices or Choices(), temporary=temporary, by_hand=True)
    _add_songs(root, _songs(sources, result), _Covers(sources), _Library(root, songs), options, result, progress, cancelled,
               running, gone, rules)
    return result


@dataclass
class _Rules:
    """How to treat songs that need more than copying"""
    choices: Choices
    temporary: bool = False
    by_hand: bool = False       # uploaded on purpose, so also when it was deleted before


def _songs(sources, result):
    """The ones Rockbox can play"""
    songs = []
    for source in sources:
        if source.name.startswith("._"):
            continue
        if source.extension in PROTECTED:
            result.problems.append((source.name, "it is copy-protected, only Apple’s software can play it"))
        elif source.extension in UNPLAYABLE:
            result.problems.append((source.name, "Rockbox can’t play this kind of file"))
        elif source.extension in PLAYABLE:
            songs.append(source)
    return songs


def _add_songs(root, songs, covers, library, options, result, progress, cancelled, running, gone, rules, tracked=None):
    """tracked: file on the computer -> the song on the iPod that was made from it"""
    if songs:
        with writing(root):
            _add_each(root, songs, covers, library, options, result, progress, cancelled, running, gone, rules,
                      tracked or {})


def _add_each(root, songs, covers, library, options, result, progress, cancelled, running, gone, rules, tracked):
    with tempfile.TemporaryDirectory(prefix="ipod-companion-", dir=_work_folder()) as work:
        for i, source in enumerate(songs):
            if cancelled():
                result.cancelled = True
                break
            progress(i / len(songs), source.name)
            try:
                entry = _add_one(root, source, covers, library, options, result, work,
                                 lambda share, at=i, name=source.name: progress((at + share) / len(songs), name),
                                 cancelled, rules, tracked.get(source.path))
                if entry:
                    result.entries[source.path] = entry
                else:
                    result.entries.pop(source.path, None)
            except Cancelled:
                result.cancelled = True
                break
            except LeftOut:
                result.left_out.append(source.name)
                result.entries.pop(source.path, None)
            except Full as e:
                left = len(songs) - i - 1
                result.problems.append((source.name if not left else f"{source.name} and {left} more", str(e)))
                break
            except MusicError as e:
                result.problems.append((source.name, _why(e)))
            except OSError as e:
                result.lost = e.errno in (errno.EIO, errno.ENODEV, errno.ENXIO)
                if e.errno == errno.EROFS:
                    result.problems.append(("Your music", "your iPod can only be read now. It needs a repair"))
                    return
                if result.lost or not connected(root):
                    break
                result.problems.append((source.name, _why(e)))
    result.lost = result.lost or gone() or not connected(root)
    if result.lost:
        result.problems.append(("Your music", "the connection to your iPod was lost"))
    elif result.added or result.replaced or result.promoted:
        _finish(root, running)


def _finish(root, running):
    playlists.update_temporary(root)
    if running and updates_itself(root):
        offer_restart(root)
    sync(root)


# ---- sync folders

def entry(source, path, cover=None, smaller=None):
    """What is remembered about a synced song: size and time of the file on the computer, the song on the iPod,
    and how that was made. cover: the size asked for, -1 without one, None if it isn't known; smaller: None if
    it makes no difference for this song."""
    try:
        stat = os.stat(source)
    except OSError as e:
        raise MusicError(_why(e)) from e
    return [stat.st_size, stat.st_mtime_ns, path, cover, smaller]


def _folder_songs(folder):
    """(sources, whether all of it could be read) of a sync folder. Hidden folders, like a disk's trash, are left out."""
    sources, errors = [], []
    top = os.path.abspath(folder)
    for path, folders, names in os.walk(top, onerror=errors.append):
        folders[:] = sorted(f for f in folders if not f.startswith("."))
        for name in sorted(names):
            full = os.path.join(path, name)
            sources.append(Source(full, os.path.relpath(full, top).replace(os.sep, "/")))
    return sources, not errors


def sync_folders(root, folders, entries, options, progress=lambda share, name: None, cancelled=lambda: False,
                 running=False, kept=lambda path: False, gone=lambda: False, songs=None, choices=None):
    """Bring the songs in some folders to the iPod. Nothing is removed: what isn't in them any more is in the
    result's gone, for the user to decide. entries: what was remembered last time. kept: songs others need."""
    result = Result()
    library = _Library(root, songs)
    found, everything, incomplete, wanted = {}, [], [], []
    for folder in folders:
        sources, complete = _folder_songs(folder)
        if os.path.realpath(root).startswith(os.path.realpath(folder).rstrip("/") + "/"):
            sources = [s for s in sources if not s.path.startswith(root.rstrip("/") + "/")]
        songs = _songs([s for s in sources if s.path not in found], result)
        if not any(s.extension in PLAYABLE for s in sources):
            result.missing.append(folder)  # perhaps a disk that isn't connected
        if not complete or folder in result.missing:
            incomplete.append(folder)
        everything += sources
        found.update((source.path, source) for source in songs)

    result.entries = dict(entries)
    for path, source in found.items():
        known = entries.get(path)
        if not known or not library.exists(known[2]):
            wanted.append(source)
            continue
        try:
            changed = known[:2] != entry(path, "")[:2]
        except MusicError as e:
            result.problems.append((source.name, _why(e)))
            continue
        merged = known[4] == MERGED
        otherwise = not merged and (known[3] not in (options.cover_size, -1) or known[4] not in (options.smaller, None))
        if merged and changed:
            wanted.append(source)  # it can be another song now
        elif options.replace and (changed or otherwise):
            wanted.append(source)
        elif changed:
            result.outdated.append(source.name)
        else:
            result.unchanged += 1

    _add_songs(root, wanted, _Covers(everything), library, options, result, progress, cancelled, running, gone,
               _Rules(choices or Choices()), {path: known[2] for path, known in entries.items() if known[4] != MERGED})
    if result.lost or result.cancelled:
        return result

    def lost_from(path):
        return path not in found and not any(path.startswith(f.rstrip("/") + "/") for f in incomplete)
    needed = {e[2].lower() for path, e in result.entries.items() if not lost_from(path)}
    # a song that got other tags is in another place now
    moved = {old: new for old, new in result.moved.items() if old.lower() not in needed and not kept(old)}
    if moved:
        remove(root, moved, running)
    for path in [p for p in result.entries if lost_from(p)]:
        song = result.entries[path][2]
        if result.entries[path][4] == MERGED or song.lower() in needed or not library.exists(song) or kept(song):
            del result.entries[path]
        else:
            result.gone[path] = song
    return result


def remove(root, paths, running=False, progress=lambda share, name: None, cancelled=lambda: False):
    """Delete songs from the iPod, with covers and folders nothing else needs. Returns the ones that are gone.

    paths: songs, or a dictionary with the song that takes the place of each one in playlists.
    """
    deleted = []
    with writing(root):
        for i, path in enumerate(paths):
            if cancelled():
                break
            progress(i / len(paths), os.path.basename(path))
            if path.startswith((".", "/")) or ".." in path.split("/") or \
                    os.path.splitext(path)[1][1:].lower() not in PLAYABLE:
                continue
            folder = os.path.dirname(path)
            for name in (path, os.path.splitext(path)[0] + ".jpg"):
                _delete(os.path.join(root, name))
            deleted.append(path)
            try:
                names = os.listdir(os.path.join(root, folder))
            except FileNotFoundError:
                continue
            if not any(os.path.splitext(n)[1][1:].lower() in PLAYABLE for n in names):
                _delete(os.path.join(root, folder, "cover.jpg"))
            _delete_empty(root, folder)
        playlists.changed(root, {p: paths[p] if isinstance(paths, dict) else None for p in deleted})
        _finish(root, running)
    return deleted


def wipe(root, paths, running=False, progress=lambda share, name: None, cancelled=lambda: False):
    """Delete all music and playlists. paths: all songs"""
    with writing(root):
        deleted = remove(root, paths, running, progress, cancelled)
        if not cancelled():
            playlists.delete(root, [p.file for p in playlists.read(root, [])])
    return deleted


def merge(root, gone, stays, songs=None, running=False):
    """Two songs become one: delete one, and put the other in its place in playlists. Returns where that one is now."""
    with writing(root):
        if is_temporary(stays) and not is_temporary(gone):
            stays = keep(root, [stays], [s for s in songs or [] if s.path != gone])[stays]
        remove(root, {gone: stays}, running)
    return stays


def keep(root, paths, songs=None, running=False):
    """Make temporary songs permanent. Returns where they are now: old path -> new path"""
    moved = {}
    with writing(root):
        library = _Library(root, songs)
        for path in paths:
            if is_temporary(path) and library.exists(path):
                moved[path] = _keep_one(root, path, library)
        _finish(root, running)
    return moved


def _keep_one(root, path, library):
    tags = _tags_or_none(os.path.join(root, path))
    there = library.find(tags)
    target = there if there and not is_temporary(there) else _move_to_music(root, path, tags, library)
    _delete(os.path.join(root, path))
    folder, own = os.path.dirname(path), os.path.splitext(path)[0] + ".jpg"
    _delete(os.path.join(root, own))
    if not any(os.path.splitext(n)[1][1:].lower() in PLAYABLE for n in os.listdir(os.path.join(root, folder))):
        _delete(os.path.join(root, folder, "cover.jpg"))
    _delete_empty(root, folder)
    library.forget(path)
    playlists.changed(root, {path: target})
    return target


def _move_to_music(root, path, tags, library):
    folder, name = os.path.split(path)
    extension = os.path.splitext(name)[1]
    folders, stem = _destination(name, folder.split("/"), tags, "Music")
    if not (tags.artist or tags.album or tags.album_artist):
        folders = ["Music", *folder.split("/")[1:]]  # they were named when it was copied
    target, number = _fit(folders, stem, extension), 2
    while library.exists(target):
        target = _fit(folders, f"{shorten(stem, LONGEST_NAME - 6)} ({number})", extension)
        number += 1
    os.makedirs(os.path.dirname(os.path.join(root, target)), exist_ok=True)
    os.rename(os.path.join(root, path), os.path.join(root, target))
    library.add(tags, target)
    own = os.path.splitext(path)[0] + ".jpg"
    for cover in (own, f"{folder}/cover.jpg"):
        data = _read(Source(os.path.join(root, cover), ""))
        if data:
            _write_cover(root, target, data, library, Result(), False)
            break
    return target


def _delete(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _delete_empty(root, folder):
    while folder and folder != "Music":
        try:
            os.rmdir(os.path.join(root, folder))
        except OSError:
            return  # other songs are in it
        folder = os.path.dirname(folder)


def connected(root):
    return os.path.isdir(os.path.join(root, ".rockbox"))


def _add_one(root, source, covers, library, options, result, work, progress, cancelled, rules, tracked=None):
    """Returns the entry of the song. tracked: the song on the iPod that was made from this file earlier"""
    extension = "." + source.extension
    if not (options.replace or tracked or source.member):
        # most songs are there already, which their tags tell without copying anything
        there, merged = _look_up(source, _tags_or_none(source.path), library, result, rules)
        if there:
            return _present(root, source, there, merged, library, result, rules)
    song_file = os.path.join(work, "song" + extension)
    _fetch(source, song_file)
    if not os.path.getsize(song_file):
        raise MusicError("the file is empty")
    tags, song = read_tags(song_file) if source.extension in TAGGED else (_tags_or_none(song_file), None)
    if source.extension in TAGGED and song is None:
        raise MusicError("the file is damaged")

    there, merged = _look_up(source, tags, library, result, rules)
    if merged:
        return _present(root, source, there, merged, library, result, rules)
    if tracked and library.exists(tracked) and tracked != there:
        if _is_same_song(os.path.join(root, tracked), tags, song_file):
            there = tracked
        else:
            result.moved[tracked] = ""
    high = is_high_resolution(tags, song)
    if there and (there in library.new or not options.replace or (rules.temporary and not is_temporary(there))):
        return _present(root, source, there, False, library, result, rules)
    if there and is_temporary(there) and not rules.temporary:
        there = _keep_one(root, there, library)

    converted = options.smaller and high
    if converted:
        song_file = _convert(song_file, tags, work)
        _, song = read_tags(song_file)

    picture, neat = _embedded(song)
    cover = make_cover(picture, options.cover_size) if picture else None
    if not cover:
        picture, neat = covers.find(source), False
        cover = make_cover(picture, options.cover_size) if picture else None
    if cover and not (neat and cover == picture) and _set_cover(song, cover):
        try:
            song.save()
        except mutagen.MutagenError as e:
            raise MusicError("its cover couldn’t be changed") from e
    if cancelled():
        raise Cancelled

    if there and there.lower().endswith(extension):
        path = there
    else:
        folders, stem = _destination(source.name, source.relative.split("/")[:-1], tags, TEMPORARY if rules.temporary else "Music")
        path = _fit(folders, stem, extension)
        # another song with this name: one has to give way, never overwrite it
        number = 2
        while library.exists(path):
            earlier = tracked and tracked.lower() == path.lower() and path not in library.new  # with other tags
            if earlier or _is_same_song(os.path.join(root, path), tags, song_file):
                if path in library.new or not options.replace:
                    result.present.append(source.name)
                    return _entry_of(source, path)
                there = path
                break
            path = _fit(folders, f"{shorten(stem, LONGEST_NAME - 6)} ({number})", extension)
            number += 1

    size = os.path.getsize(song_file)
    fs = os.statvfs(root)
    if size + (1 << 20) > fs.f_bavail * fs.f_frsize:
        raise Full("there isn’t enough space on your iPod")
    done = [0]

    def step(count):
        done[0] += count
        progress(done[0] / size)
    _copy(root, song_file, path, step, cancelled)
    if there and there != path:  # replaced by one of another kind
        os.unlink(os.path.join(root, there))
    (result.replaced if there else result.added).append(path)
    library.add(tags, path)
    result.converted += converted
    result.tags[path] = (tags.title, tags.artist, tags.album, tags.seconds)
    if tracked in result.moved:
        result.moved[tracked] = path

    if cover:
        _write_cover(root, path, cover, library, result, bool(there))
    else:
        result.without_cover += 1
    return _entry_of(source, path, options.cover_size if cover else -1, options.smaller if high else None)


def _look_up(source, tags, library, result, rules):
    """(the song on the iPod, whether it is another one that this one was merged into)"""
    song = identity(tags.title or os.path.splitext(source.name)[0], tags.artist, tags.album, tags.seconds)
    if rules.choices.is_left_out(song):
        if not rules.by_hand:
            raise LeftOut
        if song not in result.brought_back:
            result.brought_back.append(song)
    stays = rules.choices.stays_for(song)
    there = library.find_id(stays) if stays else None
    return (there, True) if there else (library.find(tags), False)


def _present(root, source, there, merged, library, result, rules):
    if is_temporary(there) and not rules.temporary:
        there = _keep_one(root, there, library)
        result.promoted.append(source.name)
    else:
        result.present.append(source.name)
    return _entry_of(source, there, *((-1, MERGED) if merged else ()))


def _entry_of(source, path, cover=None, smaller=None):
    return None if source.member else entry(source.path, path, cover, smaller)


def _write_cover(root, path, cover, library, result, replaced):
    """A cover.jpg for the folder, which Rockbox's PictureFlow wants. A song with another cover gets its own."""
    shared = f"{os.path.dirname(path)}/cover.jpg"
    new = not library.exists(shared)
    if not new:
        with open(os.path.join(root, shared), "rb") as f:
            old = f.read()
        if old == cover or (not replaced and _alike(old, cover)):
            return
        if not _alike(old, cover):
            shared = os.path.splitext(path)[0] + ".jpg"
            new = not library.exists(shared)
    write_file(os.path.join(root, shared), cover)
    library.add(Tags(), shared)
    if new and not replaced:
        result.covers.append(shared)


def _is_same_song(there, tags, song_file):
    try:
        other, _ = read_tags(there)
    except (MusicError, OSError):
        return False
    if other.title or tags.title:
        return (same(other.title), same(other.artist), same(other.album)) == \
            (same(tags.title), same(tags.artist), same(tags.album)) and abs(other.seconds - tags.seconds) < 2
    return filecmp.cmp(there, song_file, shallow=False)


def _tags_or_none(path):
    try:
        return read_tags(path)[0]
    except MusicError:
        return Tags()


def undo(root, result):
    """Take back the songs that were just added."""
    with writing(root):
        for path in [*result.added, *result.covers]:
            _delete(os.path.join(root, path))
        for path in result.added:
            _delete_empty(root, os.path.dirname(path))
        playlists.changed(root, dict.fromkeys(result.added))
        playlists.update_temporary(root)
        sync(root)


def updates_itself(root):
    """Whether Rockbox looks for new songs whenever it starts."""
    return current_settings(root).get(AUTO_UPDATE, "off").lower() == "on"


def set_updates_itself(root, wanted, running):
    with writing(root):
        change_settings(root, {AUTO_UPDATE: "on" if wanted else "off"}, (), running)


def _work_folder():
    """On the disk, because /tmp can be in memory."""
    folder = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "ipod-companion")
    os.makedirs(folder, exist_ok=True)
    return folder


def _why(error):
    if isinstance(error, OSError):
        return error.strerror or str(error)
    return str(error)
