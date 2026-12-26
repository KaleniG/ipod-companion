"""What was decided about songs, kept on the iPod so that no computer asks again.

- apart: two similar songs that both stay
- merged: a song that gave way to a similar one. It isn't copied again while that one is there
- postponed: similar songs to decide about later
- left_out: deleted songs that a sync mustn't bring back
"""
import json
import os
from dataclasses import dataclass, field

from .disk import FOLDER, writing
from .library import is_same, key
from .themes import write_file

FILE = FOLDER + "/choices.json"


def _id(value):
    title, artist, album, seconds = value
    return [str(title), str(artist), str(album), int(seconds)]


@dataclass
class Choices:
    apart: list = field(default_factory=list)       # [song, song]
    merged: list = field(default_factory=list)      # [the one that is gone, the one that stayed]
    postponed: list = field(default_factory=list)   # [song, song]
    left_out: list = field(default_factory=list)    # songs

    @classmethod
    def load(cls, root):
        try:
            with open(os.path.join(root, FILE), encoding="utf-8") as f:
                saved = json.load(f)
            pairs = {name: [[_id(a), _id(b)] for a, b in saved.get(name, [])] for name in ("apart", "merged", "postponed")}
            return cls(left_out=[_id(s) for s in saved.get("left_out", [])], **pairs)
        except (OSError, ValueError, TypeError, AttributeError):
            return cls()

    def dump(self):
        return json.dumps(vars(self), ensure_ascii=False, indent=1).encode("utf-8", "replace")

    def copy(self):
        return Choices(*(list(v) for v in vars(self).values()))

    # ---- similar songs

    def _find(self, pairs, one, other):
        for pair in pairs:
            if (is_same(pair[0], one) and is_same(pair[1], other)) or (is_same(pair[0], other) and is_same(pair[1], one)):
                return pair
        return None

    def about(self, one, other):
        """"apart", "postponed" or "" if nothing was decided"""
        return next((name for name in ("apart", "postponed") if self._find(getattr(self, name), one, other)), "")

    def forget(self, one, other):
        for pairs in (self.apart, self.postponed):
            while pair := self._find(pairs, one, other):
                pairs.remove(pair)

    def keep_both(self, one, other):
        self.forget(one, other)
        self.apart.append([one, other])

    def postpone(self, one, other):
        self.forget(one, other)
        self.postponed.append([one, other])

    def merge(self, gone, stays):
        self.forget(gone, stays)
        # what gave way to the one that goes now gives way to the one that stays
        self.merged = [[g, stays if is_same(s, gone) else s] for g, s in self.merged if not is_same(g, gone)]
        self.merged = [pair for pair in self.merged if not is_same(*pair)]
        if not is_same(gone, stays):
            self.merged.append([gone, stays])

    def stays_for(self, song):
        """The song this one gave way to, or None"""
        return next((stays for gone, stays in self.merged if is_same(gone, song)), None)

    # ---- deleted songs

    def leave_out(self, songs):
        known = {key(s) for s in self.left_out}
        for song in songs:
            if key(song) not in known:
                known.add(key(song))
                self.left_out.append(song)

    def bring_back(self, songs):
        self.left_out = [s for s in self.left_out if not any(is_same(s, other) for other in songs)]

    def is_left_out(self, song):
        return any(is_same(s, song) for s in self.left_out)


def save(root, data):
    """data: from dump()"""
    with writing(root):
        write_file(os.path.join(root, FILE), data)
