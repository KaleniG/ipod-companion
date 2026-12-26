"""How this computer uploads music to an iPod: sync folders, covers and so on.

It is kept in two places:
- on the computer, as readable JSON, in ~/.local/share/ipod-companion/ipods
- on the iPod, encrypted with a key only this computer (and user) can make: it
  comes from /etc/machine-id, which every installed system has its own of. If
  the computer loses its copy, it gets the settings back from there

What belongs to the iPod itself, like Rockbox's settings, isn't in here.
"""
import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .disk import FOLDER, writing
from .music import Options
from .themes import write_file

ID = FOLDER + "/id"                              # tells one iPod from another
COMPUTERS = FOLDER + "/computers"
MAGIC = b"ipod-companion 1\n"


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return b""


def machine_id():
    return _read("/etc/machine-id").strip() or _read("/var/lib/dbus/machine-id").strip()


def _secret(purpose, ipod):
    """32 bytes only this user on this computer can make. The machine ID itself is never written anywhere."""
    machine = machine_id()
    if not machine:
        raise OSError("this computer has no machine ID")
    return hmac.digest(machine, f"ipod-companion/{purpose}/{os.getuid()}/{ipod}".encode(), "sha256")


def _file(ipod, extension):
    """This computer's file on the iPod. The name doesn't tell which computer it is."""
    return f"{COMPUTERS}/{_secret('name', ipod)[:8].hex()}{extension}"


def encrypt(ipod, data):
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(_secret("key", ipod)).encrypt(nonce, data, MAGIC + ipod.encode())


def decrypt(ipod, blob):
    """The data, or None when it is another computer's or damaged"""
    if not blob.startswith(MAGIC):
        return None
    blob = blob[len(MAGIC):]
    try:
        return AESGCM(_secret("key", ipod)).decrypt(blob[:12], blob[12:], MAGIC + ipod.encode())
    except (InvalidTag, ValueError, OSError):
        return None


def _mark(ipod, path):
    """Stands for a song in the lists other computers can read."""
    return hashlib.blake2b(path.lower().encode(), key=ipod.encode(), digest_size=8).hexdigest()


@dataclass
class Setup:
    ipod: str = ""                                  # its ID
    serial: str = ""
    options: Options = field(default_factory=Options)
    folders: list = field(default_factory=list)     # to sync
    auto: bool = False                              # sync when connected
    songs: dict = field(default_factory=dict)       # synced: file on the computer -> music.Entry as a list
    synced: int = 0                                 # when, in seconds since 1970
    restored: bool = False                          # came from the iPod just now
    copied: bool = False                            # the iPod has the same

    def dump(self):
        return json.dumps({"ipod": self.ipod, "serial": self.serial, "options": vars(self.options), "folders": self.folders,
                           "auto": self.auto, "synced": self.synced, "songs": self.songs}, sort_keys=True).encode()

    @classmethod
    def parse(cls, data):
        """The setup in some JSON, or None"""
        try:
            saved = json.loads(data or b"")
            return cls(ipod=str(saved["ipod"]), serial=str(saved.get("serial", "")),
                       options=Options.parse(saved.get("options", {})),
                       folders=[str(f) for f in saved.get("folders", [])], auto=bool(saved.get("auto")),
                       synced=int(saved.get("synced", 0)),
                       songs={str(k): list(v) for k, v in saved.get("songs", {}).items() if len(v) == 5})
        except (ValueError, TypeError, KeyError, AttributeError):
            return None

    # ---- folders

    def holds(self, path):
        """Whether a file on the computer is in one of the sync folders."""
        return any(_inside(path, folder) for folder in self.folders)

    def forget_folder(self, folder):
        """Stop syncing a folder. Its songs stay on the iPod, as if they were uploaded by hand."""
        self.folders = [f for f in self.folders if f != folder]
        self.songs = {path: entry for path, entry in self.songs.items() if self.holds(path)}

    # ---- saving

    def save(self, base):
        """On the computer."""
        folder = os.path.join(base, "ipods")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        write_file(os.path.join(folder, self.ipod + ".json"), self.dump())
        self.copied = False

    def copy_for_ipod(self):
        """What save_copy needs, taken now so that it can be written in a thread."""
        marks = sorted({_mark(self.ipod, entry[2]) for entry in self.songs.values()})
        return self.ipod, self.dump(), "\n".join(marks).encode()


def _inside(path, folder):
    return path.startswith(folder.rstrip("/") + "/")


def save_copy(root, copy):
    """On the iPod, encrypted. Next to it is a list other computers can read, but only to ask "is this song synced?"."""
    ipod, data, marks = copy
    files = [(_file(ipod, ".songs"), marks), (_file(ipod, ".bin"), encrypt(ipod, data))]
    with writing(root):
        if _read(os.path.join(root, ID)).decode("ascii", "replace").strip() != ipod:
            write_file(os.path.join(root, ID), ipod.encode() + b"\n")
        for name, content in files:
            write_file(os.path.join(root, name), content)


def synced_by_others(root, ipod):
    """A function that tells whether another computer (or user) syncs a song."""
    folder = os.path.join(root, COMPUTERS)
    try:
        names = [n for n in os.listdir(folder) if n.endswith(".songs")]
        own = os.path.basename(_file(ipod, ".songs"))
    except OSError:
        return lambda path: False
    marks = {mark for n in names if n != own for mark in _read(os.path.join(folder, n)).split(b"\n")}
    return lambda path: bool(marks) and _mark(ipod, path).encode() in marks


def load(root, serial, base, older_options=None):
    """The setup for this iPod: the computer's own, else the iPod's copy of it, else a new one."""
    ipod = _read(os.path.join(root, ID)).decode("ascii", "replace").strip()
    if not re.fullmatch(r"[0-9a-f]{32}", ipod):
        ipod = ""
    folder = os.path.join(base, "ipods")
    if ipod:
        copy = _copy_on(root, ipod)
        setup = Setup.parse(_read(os.path.join(folder, ipod + ".json")))
        if setup and setup.ipod == ipod:
            setup.copied = copy == setup.dump()
            return setup
        setup = Setup.parse(copy)
        if setup and setup.ipod == ipod:
            setup.restored = setup.copied = True
            return setup
    elif serial.strip("0"):
        # an iPod that was erased since then
        try:
            names = os.listdir(folder)
        except OSError:
            names = []
        for name in names:
            setup = Setup.parse(_read(os.path.join(folder, name))) if name.endswith(".json") else None
            if setup and setup.serial == serial:
                return setup
    return Setup(ipod=ipod or os.urandom(16).hex(), serial=serial, options=older_options or Options())


def _copy_on(root, ipod):
    try:
        return decrypt(ipod, _read(os.path.join(root, _file(ipod, ".bin"))))
    except OSError:
        return None

