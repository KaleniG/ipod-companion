"""Searching like in a search engine: title:"hello" artist:eve duration:>4:00 -type:mp3

Every word has to be found, in any field or in the one before the colon. Quotes keep
words together, a minus leaves out what matches. duration and date also take
> < >= <= and a range like 3:00..4:00.
"""
import datetime
import re
import unicodedata

FIELDS = {
    "title": "title", "name": "title", "artist": "artist", "album": "album",
    "duration": "duration", "length": "duration", "time": "duration",
    "date": "date", "added": "date", "type": "type", "format": "type", "file": "type", "kind": "kind",
}
_TOKEN = re.compile(r"""(-?)(?:(\w+):)?((?:>=|<=|>|<)?)(?:"((?:\\.|[^"\\])*)"?|((?:\\.|[^\s"\\])+)|(?=\s|$))""")
_SIGNS = str.maketrans("’‘ʼ`´“”„«»–—", "'''''\"\"\"\"\"--")


def fold(text):
    """Capitals, accents and kinds of quotes make no difference."""
    text = unicodedata.normalize("NFKD", text.translate(_SIGNS)).casefold()
    # the marks of Japanese letters make other letters, so they stay
    text = "".join(c for c in text if not unicodedata.combining(c) or c in "゙゚")
    return " ".join(unicodedata.normalize("NFKC", text).split())


def _seconds(text):
    """(first, last second) that a length means: 3:07 is one, 3 is a whole minute"""
    parts = text.split(":")
    if not 1 <= len(parts) <= 3 or not all(p.isdigit() for p in parts):
        return None
    if len(parts) == 1:
        return int(text) * 60, int(text) * 60 + 59
    value = 0
    for part in parts:
        value = value * 60 + int(part)
    return value, value


def _days(text):
    """(first, last day) that a date means: 2026-07-16, 16/07/2026, or a whole month or year"""
    match = re.fullmatch(r"(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?", text)
    if match:
        year, month, day = match.groups()
    elif match := re.fullmatch(r"(?:(\d{1,2})[/.])?(\d{1,2})[/.](\d{4})", text):
        day, month, year = match.groups()
    else:
        return None
    try:
        first = datetime.date(int(year), int(month or 1), int(day or 1))
        if day:
            return first, first
        after = datetime.date(first.year + 1, 1, 1) if not month or first.month == 12 else first.replace(month=first.month + 1)
        return first, after - datetime.timedelta(days=1)
    except ValueError:
        return None


def _between(read, sign, text):
    """A test for a value that can be compared, or None if the text isn't one"""
    if ".." in text:
        low, high = (read(part) if part else None for part in text.split("..", 1))
        if not low and not high:
            return None
        return lambda value: (not low or value >= low[0]) and (not high or value <= high[1])
    span = read(text)
    if not span:
        return None
    return {"": lambda v: span[0] <= v <= span[1], ">": lambda v: v > span[1], "<": lambda v: v < span[0],
            ">=": lambda v: v >= span[0], "<=": lambda v: v <= span[1]}[sign]


class Fields:
    """What can be searched of one song."""

    def __init__(self, title, artist, album, seconds, added, kind, type_):
        self.seconds = int(seconds)
        self.day = datetime.date.fromtimestamp(added)
        dates = " ".join((self.day.strftime("%Y-%m-%d"), self.day.strftime("%x"), self.day.strftime("%d %B %Y")))
        minutes, rest = divmod(self.seconds, 60)
        length = f"{minutes // 60}:{minutes % 60:02d}:{rest:02d}" if minutes >= 60 else f"{minutes}:{rest:02d}"
        self.text = {name: fold(value) for name, value in (
            ("title", title), ("artist", artist), ("album", album), ("duration", length), ("date", dates),
            ("kind", kind), ("type", type_))}
        self.all = "\n".join(self.text.values())


def parse(text):
    """A function that tells whether some Fields match."""
    tests = []
    for minus, name, sign, quoted, plain in _TOKEN.findall(text.translate(_SIGNS)):
        value = re.sub(r"\\(.)", r"\1", quoted or plain)
        field = FIELDS.get(name.lower())
        if name and not field:
            value, field = f"{name}:{sign}{value}", None  # a colon in a title
        elif not field:
            value = sign + value
        wanted = fold(value)
        if not wanted:
            continue  # still being typed
        test = None
        if field == "duration" and (within := _between(_seconds, sign, wanted)):
            test = lambda song, within=within: within(song.seconds)  # noqa: E731
        elif field == "date" and (within := _between(_days, sign, wanted)):
            test = lambda song, within=within: within(song.day)  # noqa: E731
        elif field:
            test = lambda song, field=field, wanted=wanted: wanted in song.text[field]  # noqa: E731
        else:
            test = lambda song, wanted=wanted: wanted in song.all  # noqa: E731
        tests.append((test, not minus))
    return lambda song: all(test(song) == expected for test, expected in tests)
