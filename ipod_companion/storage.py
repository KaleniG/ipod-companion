"""What takes up the space on the iPod, by kind of content."""
import os
from dataclasses import dataclass, field

AUDIO = {
    "aac", "aif", "aiff", "ape", "flac", "m4a", "m4b", "m4p", "mp2", "mp3", "mpc", "oga", "ogg", "opus", "wav", "wma", "wv",
}
IMAGES = {"bmp", "gif", "ithmb", "jpeg", "jpg", "png", "tif", "tiff"}
VIDEO = {"avi", "m4v", "mkv", "mov", "mp4", "mpeg", "mpg"}
FORMATS = {
    "m4a": "M4A", "m4b": "Audiobook", "m4p": "Protected AAC", "aif": "AIFF", "oga": "Ogg Vorbis", "ogg": "Ogg Vorbis",
    "opus": "Opus", "mpc": "Musepack", "wv": "WavPack", "ape": "Monkey’s Audio",
}

MUSIC, ART, MEDIA, THEMES, SYSTEM, OTHER = "music", "art", "media", "themes", "system", "other"
ORDER = (MUSIC, ART, MEDIA, THEMES, SYSTEM, OTHER)
TITLES = {
    MUSIC: "Music", ART: "Album Art", MEDIA: "Photos and Videos", THEMES: "Themes and Fonts",
    SYSTEM: "System", OTHER: "Other Files",
}
THEME_FOLDERS = {"wps", "backdrops", "fonts", "font", "icons", "themes"}
SYSTEM_FOLDERS = {".rockbox", ".ipod-companion", "ipod_control", "system volume information", ".trashes", ".spotlight-v100", ".fseventsd"}


@dataclass
class Usage:
    total: int = 0
    free: int = 0
    sizes: dict = field(default_factory=lambda: dict.fromkeys(ORDER, 0))
    files: dict = field(default_factory=lambda: dict.fromkeys(ORDER, 0))
    formats: list = field(default_factory=list)  # (name, songs, bytes), largest first
    songs: list = field(default_factory=list)    # (path from the top, bytes, when it was copied)


def kind_of(folders, extension, beside_music):
    """The category of a file from the folders it is in (lowercase, from the top)."""
    top = folders[0] if folders else ""
    if top == ".rockbox":
        return THEMES if len(folders) > 1 and folders[1] in THEME_FOLDERS else SYSTEM
    if extension in AUDIO:
        return MUSIC
    if top in SYSTEM_FOLDERS:
        return SYSTEM
    if extension in VIDEO:
        return MEDIA
    if extension in IMAGES:
        return ART if beside_music or top == "music" else MEDIA
    if top == "photos":
        return MEDIA
    if extension in ("m3u", "m3u8", "cue", "lrc"):
        return MUSIC
    return OTHER


def measure(root, cancelled=lambda: False):
    """Add up every file. Sizes are the space really taken, so they match the free space."""
    fs = os.statvfs(root)
    usage = Usage(total=fs.f_blocks * fs.f_frsize, free=fs.f_bavail * fs.f_frsize)
    formats = {}
    stack = [(root, ())]
    while stack:
        if cancelled():
            return None
        path, folders = stack.pop()
        try:
            with os.scandir(path) as entries:
                entries = list(entries)
        except OSError:
            continue
        files = []
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                stack.append((entry.path, (*folders, entry.name.lower())))
            else:
                files.append((entry, os.path.splitext(entry.name)[1][1:].lower()))
        beside_music = any(extension in AUDIO for _, extension in files)
        for entry, extension in files:
            try:
                stat = entry.stat(follow_symlinks=False)
                size = stat.st_blocks * 512
            except OSError:
                continue
            kind = kind_of(folders, extension, beside_music)
            usage.sizes[kind] += size
            usage.files[kind] += 1
            if kind == MUSIC and extension in AUDIO:
                usage.songs.append((os.path.relpath(entry.path, root).replace(os.sep, "/"), stat.st_size, stat.st_mtime))
                name = FORMATS.get(extension, extension.upper())
                songs, total = formats.get(name, (0, 0))
                formats[name] = (songs + 1, total + size)
    # the rest is the file system's own: folders and tables
    usage.sizes[SYSTEM] += max(0, usage.total - usage.free - sum(usage.sizes.values()))
    usage.formats = sorted(((n, s, b) for n, (s, b) in formats.items()), key=lambda f: -f[2])
    return usage
