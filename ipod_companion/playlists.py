"""Playlists the way Rockbox keeps them: text files with one song per line, in /Playlists.

New ones are .m3u8, which always means UTF-8. Older .m3u files are read too, and
become .m3u8 when they are changed.
"""
import os
from dataclasses import dataclass, field

from .disk import writing
from .library import TEMPORARY, is_temporary
from .storage import AUDIO
from .themes import current_settings, sync, write_file

TEMPORARY_NAME = "Temporary Songs"      # made by the app from the songs that are being tried


@dataclass
class Playlist:
    name: str
    file: str                                       # from the top of the iPod
    songs: list = field(default_factory=list)       # paths, as they are on the disk
    missing: int = 0                                # songs that aren't on the iPod

    @property
    def automatic(self):
        return self.name.lower() == TEMPORARY_NAME.lower()


def folder(root):
    """Where Rockbox looks for playlists."""
    chosen = current_settings(root).get("playlist catalog directory", "").replace("/<HDD0>", "").strip("/")
    return chosen if chosen and os.path.isdir(os.path.join(root, chosen)) else "Playlists"


def _files(root):
    base = folder(root)
    try:
        names = sorted(os.listdir(os.path.join(root, base)), key=str.casefold)
    except OSError:
        return []
    return [f"{base}/{n}" for n in names if n.lower().endswith((".m3u8", ".m3u")) and not n.startswith(".")]


def _lines(root, file):
    """The songs in a playlist file, as paths from the top of the iPod"""
    try:
        with open(os.path.join(root, file), "rb") as f:
            data = f.read()
    except OSError:
        return []
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")
    paths = []
    for line in text.splitlines():
        line = line.strip().replace("\\", "/")
        if not line or line.startswith("#"):
            continue
        line = line.replace("/<HDD0>", "", 1)
        if not line.startswith("/"):
            line = os.path.dirname(file) + "/" + line
        paths.append(os.path.normpath("/" + line).lstrip("/"))
    return paths


def read(root, songs):
    """All playlists. songs: the paths of the songs that are on the iPod"""
    there = {path.lower(): path for path in songs}
    found = []
    for file in _files(root):
        lines = _lines(root, file)
        paths = [there[line.lower()] for line in lines if line.lower() in there]
        found.append(Playlist(os.path.splitext(os.path.basename(file))[0], file, paths, len(lines) - len(paths)))
    return found


def _write(root, file, songs):
    write_file(os.path.join(root, file), "".join(f"/{path}\n" for path in songs).encode())


def _delete(root, file):
    try:
        os.unlink(os.path.join(root, file))
    except FileNotFoundError:
        pass


def file_for(root, name):
    return f"{folder(root)}/{name}.m3u8"


def save(root, name, songs, old=None):
    """Write a playlist. old: its file until now, if it had another name. Returns the file."""
    file = file_for(root, name)
    with writing(root):
        if old and old != file and old.lower() == file.lower():
            # only capitals change, which FAT32 doesn't do in one step
            _write(root, old, songs)
            os.rename(os.path.join(root, old), os.path.join(root, file + ".part"))
            os.rename(os.path.join(root, file + ".part"), os.path.join(root, file))
        else:
            _write(root, file, songs)
            if old and old != file:
                _delete(root, old)
    return file


def delete(root, files):
    with writing(root):
        for file in files:
            if file in _files(root):
                _delete(root, file)
        sync(root)


def changed(root, songs):
    """Songs were moved or deleted: keep the playlists right. songs: old path -> new path, or None"""
    songs = {old.lower(): new for old, new in songs.items()}
    for file in _files(root):
        lines = _lines(root, file)
        if not any(line.lower() in songs for line in lines):
            continue
        result, there = [], {line.lower() for line in lines}
        for line in lines:
            new = songs.get(line.lower(), line)
            if new is None or (new is not line and new.lower() in there and new.lower() != line.lower()):
                continue  # deleted, or its replacement is in the list already
            result.append(new)
        target = os.path.splitext(file)[0] + ".m3u8"
        _write(root, target, result)
        if target.lower() != file.lower():
            _delete(root, file)


def update_temporary(root):
    """The playlist with everything that is being tried. It goes when nothing is."""
    songs = []
    for path, folders, names in os.walk(os.path.join(root, TEMPORARY)):
        folders.sort(key=str.casefold)
        songs += [os.path.relpath(os.path.join(path, n), root).replace(os.sep, "/") for n in sorted(names, key=str.casefold)
                  if os.path.splitext(n)[1][1:].lower() in AUDIO]
    file = file_for(root, TEMPORARY_NAME)
    if not songs:
        _delete(root, file)
        return
    # the order of the ones that were in it already stays
    order = {path.lower(): i for i, path in enumerate(_lines(root, file))}
    songs.sort(key=lambda path: order.get(path.lower(), len(order)))
    if [s.lower() for s in songs] != list(order) and all(map(is_temporary, songs)):
        _write(root, file, songs)
