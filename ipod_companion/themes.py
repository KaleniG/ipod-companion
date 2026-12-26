"""Rockbox's themes: what each one is made of, and adding, choosing and removing them.

A theme is a .cfg file in /.rockbox/themes that points to its other files: the
skins (.wps, .sbs, .fms) with a folder of pictures each, a font, icons and a
backdrop. Themes share files, so one is removed without what others still use.
"""
import ctypes
import io
import os
import re
import tarfile
import zipfile
from dataclasses import dataclass, field

FOLDERS = ("wps", "backdrops", "fonts", "icons", "themes")
# what can be in them; the rest of an archive (notes, sources, programs) stays out
EXTENSIONS = {
    "wps": {"wps", "sbs", "fms", "rwps", "rsbs", "rfms", "bmp"},
    "backdrops": {"bmp"},
    "fonts": {"fnt"},
    "icons": {"bmp", "icons"},
    "themes": {"cfg", "colours"},
}
SKINS = ("wps", "sbs", "fms", "rwps", "rsbs", "rfms")
# setting -> (folder, extension) of the file it names
FILES = {
    **{skin: ("wps", "." + skin) for skin in SKINS},
    "font": ("fonts", ".fnt"), "remote font": ("fonts", ".fnt"),
    "backdrop": ("backdrops", ".bmp"),
    "iconset": ("icons", ".bmp"), "viewers iconset": ("icons", ".bmp"),
    "remote iconset": ("icons", ".bmp"), "remote viewers iconset": ("icons", ".bmp"),
    "filetype colours": ("themes", ".colours"),
}
# When another theme is chosen these don't carry over if it doesn't mention them:
# they name the previous theme's files, or fit only its layout
RESET = set(FILES) - {"font", "remote font"} | {"ui viewport", "remote ui viewport"}

# Rockbox's own: used when nothing else is chosen, so never removed
STOCK_NAMES = {"cabbiev2", "rockbox_failsafe", "rockbox_default", "rockbox_default_icons", "classic_statusbar"}
STOCK_PREFIXES = ("icons/tango_icons", "icons/viewers.")
STOCK_FONTS = {"08-rockfont.fnt", "11-sazanami-mincho.fnt", "12-adobe-helvetica.fnt", "15-adobe-helvetica.fnt"}

OWN_COPY = b"iPod Companion copy"  # marks the zip files save_copy makes
MAX_BYTES = 400 * 1024 * 1024   # of one dropped file; themes have a few MB
MAX_FILES = 20000
FORBIDDEN = re.compile(r'[<>:"|?*\\\x00-\x1f]')  # in names on the iPod's file system


class ThemeError(Exception):
    """Something to tell the user."""


@dataclass
class Theme:
    name: str
    path: str                                    # themes/Name.cfg, from .rockbox
    settings: dict = field(default_factory=dict)
    files: set = field(default_factory=set)      # everything it uses (lowercase)
    missing: list = field(default_factory=list)  # names of files it needs that aren't there
    own_size: int = 0                            # of the files no other theme uses
    current: bool = False
    stock: bool = False


@dataclass
class Collection:
    """The themes on an iPod."""
    root: str
    themes: list = field(default_factory=list)
    files: dict = field(default_factory=dict)    # lowercase path from .rockbox -> (path, bytes)
    kept: set = field(default_factory=set)       # used by the current settings or Rockbox itself
    unused: dict = field(default_factory=dict)   # folder -> files no theme uses

    def theme(self, name):
        return next((t for t in self.themes if t.name.lower() == name.lower()), None)

    def get(self, name):
        theme = self.theme(name)
        if not theme:
            raise ThemeError(f"{name} isn’t on your iPod any more")
        return theme

    def used_by_others(self, theme):
        return self.kept.union(*(t.files for t in self.themes if t is not theme))

    def size(self, files):
        return sum(self.files[f][1] for f in files)


# ---- reading

def parse(text):
    """The settings in a .cfg file."""
    settings = {}
    for line in text.splitlines():
        name, separator, value = line.strip().lstrip("﻿").partition(":")
        if separator and not name.startswith("#"):
            settings[name.strip().lower()] = value.strip()
    return settings


def _read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def _base(root):
    return os.path.join(root, ".rockbox")


def _list_files(root):
    files = {}
    base = _base(root)
    stack = [folder for folder in FOLDERS if os.path.isdir(os.path.join(base, folder))]
    while stack:
        folder = stack.pop()
        with os.scandir(os.path.join(base, folder)) as entries:
            for entry in entries:
                path = f"{folder}/{entry.name}"
                if entry.is_dir(follow_symlinks=False):
                    stack.append(path)
                else:
                    files[path.lower()] = (path, entry.stat(follow_symlinks=False).st_size)
    return files


def target(setting, value):
    """The file a setting names, from .rockbox and in lowercase, or None."""
    if setting not in FILES or value in ("", "-"):
        return None
    folder, extension = FILES[setting]
    value = value.replace("\\", "/")
    value = re.sub(r"^/<[^>]*>", "", value).lower()
    if value.startswith("/"):
        return value[len("/.rockbox/"):] if value.startswith("/.rockbox/") else None
    return f"{folder}/{value}" if value.endswith(extension) else f"{folder}/{value}{extension}"


def _skin_files(root, skin, files, read=None):
    """What a skin uses: the folder with its name, and the fonts it loads."""
    used, missing = {skin}, []
    prefix = os.path.splitext(skin)[0] + "/"
    used.update(f for f in files if f.startswith(prefix))
    text = read(skin) if read else _read_text(os.path.join(_base(root), files[skin][0]))
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    for font in re.findall(r"%Fl\(\s*\d+\s*,\s*([^,)]+)", text):
        path = "fonts/" + font.strip().lower()
        if path in files:
            used.add(path)
        elif font.strip() != "-":
            missing.append(font.strip())
    for path in re.findall(r"/\.rockbox/([^,)|<>\n]+)", text):
        if path.strip().lower() in files:
            used.add(path.strip().lower())
    return used, missing


def _uses(root, settings, files, read=None):
    """(files, missing names) of a theme or of the current settings."""
    used, missing = set(), []
    for setting, value in settings.items():
        path = target(setting, value)
        if not path:
            continue
        if path not in files:
            missing.append(os.path.basename(value.replace("\\", "/")))
            continue
        if setting in SKINS:
            more, gone = _skin_files(root, path, files, read)
            used |= more
            missing += gone
        else:
            used.add(path)
        stem = os.path.splitext(path)[0]
        used.update(p for p in (stem + ".icons",) if path.startswith("icons/") and p in files)
    # Rockbox keeps a cache of letters next to a font
    used.update(p for p in [f[:-4] + ".gc" for f in used if f.endswith(".fnt")] if p in files)
    return used, list(dict.fromkeys(missing))


def _is_stock(path):
    folder, _, rest = path.partition("/")
    name = os.path.splitext(rest.split("/")[0])[0]
    return (name in STOCK_NAMES or path.startswith(STOCK_PREFIXES)
            or folder == "fonts" and (rest in STOCK_FONTS or rest[:-3] + ".fnt" in STOCK_FONTS))


def _font_pack(root):
    """The fonts of Rockbox's own font package."""
    text = _read_text(os.path.join(_base(root), "rocks", "viewers", "rockbox-fonts.config"))
    return {f"fonts/{name.strip().lower()}.fnt" for name in re.findall(r"^font:(.+)$", text, re.M)}


def _config_path(root):
    """The settings Rockbox will start with: a .new file replaces the usual one at the next start."""
    path = os.path.join(_base(root), "config.cfg")
    return path + ".new" if os.path.exists(path + ".new") else path


def collect(root):
    files = _list_files(root)
    config = parse(_read_text(_config_path(root)))
    collection = Collection(root=root, files=files)
    fonts = _font_pack(root)
    collection.kept = _uses(root, config, files)[0] | {f for f in files if _is_stock(f)}
    collection.kept |= {f for f in files if f in fonts or f.endswith(".gc") and f[:-3] + ".fnt" in fonts}

    for key, (path, _) in files.items():
        if not re.fullmatch(r"themes/[^/]+\.cfg", key) or os.path.basename(path).startswith("._"):
            continue
        settings = parse(_read_text(os.path.join(_base(root), path)))
        used, missing = _uses(root, settings, files)
        name = os.path.splitext(os.path.basename(path))[0]
        collection.themes.append(Theme(name=name, path=path, settings=settings, files=used | {key}, missing=missing,
                                       stock=name.lower() in STOCK_NAMES))
    collection.themes.sort(key=lambda t: t.name.casefold())
    _mark_current(collection.themes, config)
    rockbox = {f for f in collection.kept if _is_stock(f)} | fonts
    for theme in collection.themes:
        theme.own_size = collection.size(theme.files - rockbox.union(
            *(t.files for t in collection.themes if t is not theme)))

    used = collection.kept.union(*(t.files for t in collection.themes))
    for key in files:
        if key not in used:
            collection.unused.setdefault(key.split("/")[0], set()).add(key)
    return collection


def _mark_current(themes, config):
    """The theme whose skins are the ones in use; with more than one, the closest match."""
    def score(theme):
        same = [target(k, v) == target(k, config.get(k, "")) for k, v in theme.settings.items() if k in ("wps", "sbs")]
        if not same or not all(same) or not target("wps", theme.settings.get("wps", "")):
            return -1
        return sum(config.get(k, "").lower() == v.lower() for k, v in theme.settings.items())
    best = max(themes, key=score, default=None)
    if best and score(best) >= 0:
        best.current = True


# ---- writing

def sync(root):
    """Wait until everything is on the iPod."""
    fd = os.open(root, os.O_RDONLY)
    try:
        ctypes.CDLL(None).syncfs(fd)
    finally:
        os.close(fd)


def write_file(path, data):
    """Replace a file in one step, so an unplugged cable never leaves half of one."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".part"
    try:
        with open(temporary, "wb") as f:
            f.write(data)
        os.replace(temporary, path)
    except OSError:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _delete(collection, files, progress=lambda share: None):
    base = _base(collection.root)
    folders = set()
    for i, key in enumerate(sorted(files)):
        progress(i / len(files))
        path = collection.files[key][0]
        try:
            os.unlink(os.path.join(base, path))
        except FileNotFoundError:
            pass
        folder = os.path.dirname(path)
        while "/" in folder:  # never the main folders themselves
            folders.add(folder)
            folder = os.path.dirname(folder)
    for folder in sorted(folders, key=len, reverse=True):
        try:
            os.rmdir(os.path.join(base, folder))
        except OSError:
            pass  # not empty


def save_copy(collection, files, archive, progress=lambda share: None):
    """Put files in a zip that can be dropped on the app to get them back."""
    os.makedirs(os.path.dirname(archive), exist_ok=True)
    temporary = archive + ".part"
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as z:
        z.comment = OWN_COPY
        for i, key in enumerate(sorted(files)):
            progress(i / len(files))
            path = collection.files[key][0]
            z.writestr(".rockbox/" + path, _read_bytes(os.path.join(_base(collection.root), path)))
    os.replace(temporary, archive)


def remove(collection, theme, archive=None):
    """Remove a theme and the files only it uses. With archive, keep a copy there first."""
    if theme.current:
        raise ThemeError("Choose another theme first, then remove this one.")
    if theme.stock:
        raise ThemeError("Rockbox needs this theme.")
    if archive:
        save_copy(collection, theme.files, archive)
    _delete(collection, theme.files - collection.used_by_others(theme))
    sync(collection.root)


def clean_up(collection, folders, archive=None, progress=lambda share: None):
    """Remove the files in these folders that no theme uses. Returns the bytes freed."""
    files = set().union(*(collection.unused.get(folder, ()) for folder in folders))
    size = collection.size(files)
    if archive and files:
        save_copy(collection, files, archive, lambda share: progress(share / 2))
        _delete(collection, files, lambda share: progress(0.5 + share / 2))
    else:
        _delete(collection, files, progress)
    sync(collection.root)
    return size


def choose(collection, theme, running):
    """Make Rockbox start with this theme."""
    change_settings(collection.root, theme.settings, RESET, running)


def current_settings(root):
    """Rockbox's settings, as it finds them the next time it starts."""
    try:
        return parse(_read_text(_config_path(root)))
    except OSError:
        return {}


def change_settings(root, new, forget, running):
    """Give Rockbox new settings. The ones in forget go back to what Rockbox starts with.

    While Rockbox runs (its USB mode) it has the old settings in memory, but it
    reads them again when it restarts, see offer_restart.
    """
    path = _config_path(root)
    known = {name.lower() for name in (*new, *forget)}  # some have capitals
    lines = []
    for line in _read_text(path).splitlines():
        name, separator, _ = line.partition(":")
        name = name.strip().lower()
        if separator and not line.lstrip().startswith("#") and name in known:
            continue
        lines.append(line)
    lines += [f"{name}: {value}" for name, value in new.items()]
    data = "\r\n".join(lines).encode() + b"\r\n"
    final = os.path.join(_base(root), "config.cfg")
    if os.path.exists(final):
        write_file(final + ".old", _read_bytes(final))
    write_file(final, data)
    if path != final:
        os.unlink(path)
    if running:
        offer_restart(root)
    sync(root)


def offer_restart(root):
    """Rockbox offers a restart by itself after the cable is unplugged if its program file changed, so give it a new date."""
    program = os.path.join(_base(root), "rockbox.ipod")
    if os.path.exists(program):
        os.utime(program)


# ---- adding

def _entries(source, depth=0):
    """(path, size, read) of every file in a dropped archive or folder.

    A zip in a zip counts as a folder. source can also be an open file, for those.
    """
    if isinstance(source, str) and os.path.isdir(source):
        top = os.path.dirname(os.path.abspath(source))
        for folder, _, names in os.walk(source):
            for name in names:
                path = os.path.join(folder, name)
                if os.path.isfile(path):
                    yield (os.path.relpath(path, top).replace(os.sep, "/"), os.path.getsize(path),
                           lambda p=path: _read_bytes(p))
        return
    if zipfile.is_zipfile(source):
        archive = zipfile.ZipFile(source)
        for info in archive.infolist():
            if info.is_dir():
                continue
            if info.flag_bits & 1:
                raise ThemeError("it is protected with a password")
            name = info.filename.replace("\\", "/")
            if name.lower().endswith(".zip") and depth < 1 and "__MACOSX" not in name:
                if info.file_size > MAX_BYTES:
                    raise ThemeError("it is too large to be a theme")
                inner = io.BytesIO(archive.read(info))
                if zipfile.is_zipfile(inner):
                    for path, size, read in _entries(inner, depth + 1):
                        yield f"{name}/{path}", size, read
                continue
            yield name, info.file_size, lambda i=info: archive.read(i)
        return
    try:
        archive = tarfile.open(source)
    except (tarfile.TarError, OSError):
        raise ThemeError("it isn’t a zip file or a folder") from None
    for member in archive.getmembers():
        if member.isfile():
            yield member.name, member.size, lambda m=member: archive.extractfile(m).read()


@dataclass
class Package:
    """Theme files found in something that was dropped."""
    themes: list                                 # names
    files: dict                                  # path from .rockbox -> read
    size: int = 0


def _place(path):
    """(where .rockbox would be, path from it) of a theme file in an archive, or None."""
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if not parts or ".." in parts or any(p == "__MACOSX" for p in parts) or parts[-1].startswith("._"):
        return None
    lower = [p.lower() for p in parts]
    if ".rockbox" in lower:
        at = len(lower) - 1 - lower[::-1].index(".rockbox") + 1
    else:
        at = next((i for i, p in enumerate(lower[:-1]) if p in FOLDERS), None)
    if at is None or at >= len(parts) - 1 or lower[at] not in FOLDERS:
        return None
    if os.path.splitext(lower[-1])[1][1:] not in EXTENSIONS[lower[at]]:
        return None
    return "/".join(parts[:at]), "/".join([lower[at], *parts[at + 1:]])


def _add_missing_cfg(files):
    """Some themes have only skins, to be picked one by one. Give those a .cfg file."""
    if any(re.fullmatch(r"themes/[^/]+\.cfg", f, re.I) for f in files):
        return
    skins = {}
    for path in files:
        match = re.fullmatch(r"wps/([^/]+)\.(wps|sbs|fms)", path, re.I)
        if match:
            skins.setdefault(match[1], {})[match[2].lower()] = path
    for name, paths in skins.items():
        if "wps" in paths:
            text = "".join(f"{skin}: /.rockbox/{path}\r\n" for skin, path in sorted(paths.items())).encode()
            files[f"themes/{name}.cfg"] = (len(text), lambda t=text: t)


def _is_own_copy(source):
    if os.path.isdir(source) or not zipfile.is_zipfile(source):
        return False
    with zipfile.ZipFile(source) as z:
        return z.comment == OWN_COPY


def open_package(source, screen=None):
    """Find the themes in a dropped file or folder. screen: (width, height) of the iPod."""
    groups = {}
    count = total = 0
    own = False
    try:
        own = _is_own_copy(source)
        for path, size, read in _entries(source):
            placed = _place(path)
            if not placed:
                continue
            count, total = count + 1, total + size
            if not own and (count > MAX_FILES or total > MAX_BYTES):
                raise ThemeError("it is too large to be a theme")
            if FORBIDDEN.search(placed[1]) or any(p.endswith((" ", ".")) for p in placed[1].split("/")):
                raise ThemeError(f"the iPod can’t store a file with the name “{os.path.basename(placed[1])}”")
            groups.setdefault(placed[0], {})[placed[1]] = (size, read)
    except (zipfile.BadZipFile, tarfile.TarError, NotImplementedError, EOFError) as e:
        raise ThemeError("the file is damaged") from e

    if not own:
        for files in groups.values():
            _add_missing_cfg(files)
    groups = {top: files for top, files in groups.items()
              if own or any(re.fullmatch(r"themes/[^/]+\.cfg", f, re.I) for f in files)}
    if not groups:
        raise ThemeError("there is no Rockbox theme in it")
    # one archive can have a version for every screen size
    if screen:
        sizes = {top: re.findall(r"(?<!\d)(\d{2,4})x(\d{2,4})(?!\d)", top) for top in groups}
        here = (str(screen[0]), str(screen[1]))
        fitting = [top for top in groups if here in sizes[top]] or [top for top in groups if not sizes[top]]
        if not fitting:
            raise ThemeError(f"it is for another screen size, not {here[0]} × {here[1]}")
        groups = {top: groups[top] for top in fitting}

    files = {}
    for group in groups.values():
        for path, entry in group.items():
            files.setdefault(path.lower(), (path, *entry))
    return Package(
        themes=sorted((os.path.splitext(os.path.basename(p))[0] for p, _, _ in files.values()
                       if p.lower().startswith("themes/") and p.lower().endswith(".cfg")), key=str.casefold),
        files={path: read for path, _, read in files.values()},
        size=sum(size for _, size, _ in files.values()),
    )


def install(collection, package, progress=lambda share: None):
    """Copy a package's files to the iPod. Returns the files that were left as they are."""
    fs = os.statvfs(collection.root)
    if package.size + len(package.files) * fs.f_frsize > fs.f_bavail * fs.f_frsize:
        raise ThemeError("there isn’t enough space on your iPod")
    updated = {name.lower() for name in package.themes}
    others = collection.kept.union(*(t.files for t in collection.themes if t.name.lower() not in updated))
    kept = []
    # the .cfg files last: a theme shows up only once all of it is there
    order = sorted(package.files, key=lambda p: (p.lower().endswith(".cfg"), p.lower()))
    for i, path in enumerate(order):
        try:
            data = package.files[path]()
        except (zipfile.BadZipFile, tarfile.TarError, EOFError, RuntimeError) as e:
            raise ThemeError("the file is damaged") from e
        existing = collection.files.get(path.lower())
        if existing:
            there = os.path.join(_base(collection.root), existing[0])
            if existing[1] == len(data) and _read_bytes(there) == data:
                progress((i + 1) / len(order))
                continue
            # A font of the same name is the same font, perhaps with letters
            # added to it. Other shared files must keep fitting the other themes.
            if existing[1] and (path.lower().startswith("fonts/") or path.lower() in others):
                kept.append(os.path.basename(path))
                progress((i + 1) / len(order))
                continue
            write_file(there, data)
        else:
            write_file(os.path.join(_base(collection.root), path), data)
        progress((i + 1) / len(order))
    sync(collection.root)
    return kept
