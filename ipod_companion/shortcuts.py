"""Rockbox's Shortcuts menu: .rockbox/shortcuts.txt

[shortcut]
type: browse
data: /Music/Eve/
name: Eve
"""
import os
from dataclasses import dataclass

from .themes import write_file

FILE = ".rockbox/shortcuts.txt"
HEADER = "[shortcut]"
LONGEST_NAME = 63           # bytes
# what each kind is called; the others Rockbox knows are kept, but can't be made here
KINDS = {"browse": "Folder", "file": "Open", "setting": "Setting", "apply": "Change a Setting", "time": "Sleep Timer",
         "shutdown": "Switch Off", "reboot": "Restart", "separator": "Line", "playlist menu": "Playlist Menu", "debug": "Debug"}


@dataclass
class Shortcut:
    type: str
    data: str = ""
    name: str = ""
    icon: str = "-1"
    talkclip: str = ""

    def title(self):
        """What is shown in the menu"""
        if self.name:
            return self.name
        if self.type == "time" and self.data.startswith("sleep"):
            minutes = self.data[5:].strip()
            return f"Sleep in {minutes} minutes" if minutes else "Start or stop the sleep timer"
        if self.type in ("browse", "file", "playlist menu"):
            return self.data.rstrip("/").rsplit("/", 1)[-1] or "Files"
        return self.data or KINDS.get(self.type, self.type)


def read(root):
    try:
        with open(os.path.join(root, FILE), encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    found, fields = [], None
    for line in [*lines, HEADER]:
        line = line.strip()
        if line.lower() == HEADER:
            if fields and fields.get("type"):
                found.append(Shortcut(**{k: fields.get(k, d) for k, d in
                                         (("type", ""), ("data", ""), ("name", ""), ("icon", "-1"), ("talkclip", ""))}))
            fields = {}
        elif fields is not None and ":" in line and not line.startswith("#"):
            name, _, value = line.partition(":")
            fields.setdefault(name.strip().lower(), value.strip())
    return found


def write(root, shortcuts):
    text = "".join(f"{HEADER}\ntype: {s.type}\ndata: {s.data}\nname: {s.name}\nicon: {s.icon or -1}\ntalkclip: {s.talkclip}\n\n"
                   for s in shortcuts)
    write_file(os.path.join(root, FILE), text.encode())
