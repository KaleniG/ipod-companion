"""A picture of a theme: Rockbox's main menu the way the theme draws it.

This follows Rockbox's skin engine closely enough for a menu that isn't moving:
viewports, pictures, conditions, fonts and colors. What it doesn't know is left out.
"""
import os
import re
import struct

from .themes import target

MENU = [("Files", 29), ("Database", 0), ("Now Playing", 25), ("Settings", 20), ("Recording", 21), ("FM Radio", 28),
        ("Playlists", 2), ("Plugins", 9), ("System", 24), ("Shortcuts", 10)]  # with their pictures in an icon set
CUTOFF = 0xFFDB  # font files larger than this have 32-bit offsets
BATTERY = 80
VOLUME, QUIETEST = -25, -89

# with text, or a number of things to choose from; everything else is "no" or empty
TEXTS = {
    "Lt": "Rockbox", "cH": "10", "ck": "10", "cI": "10", "cl": "10", "cM": "30", "cS": "00", "cP": "AM", "cp": "am",
    "cd": "25", "ce": "25", "cm": "12", "cy": "26", "cY": "2026", "ca": "Fri", "cb": "Dec", "bl": str(BATTERY),
    "pv": str(VOLUME), "cc": "c", "tp": "t", "Rp": "r", "bt": "8h 0m", "pe": "0", "pp": "0", "mp": "0", "mm": "0",
    "cs": "1", "cf": "0",
}
NUMBERS = {"mp": 1, "mm": 1, "cs": 1, "cf": 1, "cu": 5, "cw": 6, "Li": 32}
TAGS = sorted("""ac al aL ar aR ax if and or fb fc ff fk fm fn fp fs fv d ft Fb Fc Ff Fk Fm Fn Fp Fs Fv D xl xd X x x9 Vd
VI Vp Vf Vb Vs Vg VB Vl Vi V bl bv bt bs bc bp bu cc cd ce cf cH ck cI cl cm cM cS cy cY cP cp ca cb cu cw ia ic id iA
iG ig ik in it iv iy iC Ia Ic Id IA IG Ig Ik In It Iv Iy IC Sp Ss lh mh mr mm mp mv pm pL pR pf pb pv px pc pr pt Pt pS
pE pp pe pn ps rp rr ra rg xf tp tt tm ts ta tb tf tr tl th Ti Tn Tf Tc tx ty tz s t we wd wi Fl Cl Cd C Lt LT LR LC LN
Li LI Lb Lc LB QT Qt QR Qr QB Qb QL Ql St Sx Sr Tl T Tp cs Rp Rr Rf Re Rb Rm Rs Rn Rh vs vg vl ss dr""".split(),
              key=len, reverse=True)
QUIET = {"xl", "x", "X", "Vf", "Vb", "Vg", "VB", "Vp", "we", "wd", "wi", "Fl", "Cl", "T"}  # a line of only these takes no room


# ---- files

class Font:
    """Rockbox's bitmap fonts (RB12)."""

    def __init__(self, path):
        self.file = open(path, "rb")
        try:
            self._read_head()
        except (ValueError, struct.error):
            self.file.close()
            raise

    def _read_head(self):
        head = self.file.read(36)
        if head[:4] != b"RB12":
            raise ValueError("not a font")
        _, self.height, self.ascent, self.depth = struct.unpack_from("<4H", head, 4)
        self.first, self.default, self.size, self.bits, offsets, self.widths = struct.unpack_from("<6I", head, 12)
        self.wide = self.bits >= CUTOFF
        align = 4 if self.wide else 2
        self.offsets = (36 + self.bits + align - 1) // align * align
        self.has_offsets = offsets > 0
        self.width_table = self.offsets + offsets * align
        self.cache = {}

    def close(self):
        self.file.close()

    def _read(self, at, count):
        self.file.seek(at)
        return self.file.read(count)

    def glyph(self, char):
        """(width, rows) with 0-15 for how opaque each pixel is"""
        if char in self.cache:
            return self.cache[char]
        code = ord(char)
        if not self.first <= code < self.first + self.size:
            code = self.default
        code -= self.first
        width = self._read(self.width_table + code, 1)[0] if self.widths else struct.unpack("<H", self._read(4, 2))[0]
        if self.has_offsets:
            at = struct.unpack("<I" if self.wide else "<H", self._read(self.offsets + code * (4 if self.wide else 2),
                                                                      4 if self.wide else 2))[0]
        else:
            at = code * width * ((self.height + 7) // 8)
        if self.depth:  # 4 bits a pixel, one after the other, 0 is solid
            data = self._read(36 + at, (width * self.height + 1) // 2)
            flat = [15 - (b >> s & 15) for b in data for s in (0, 4)]
            rows = [flat[y * width:(y + 1) * width] for y in range(self.height)]
        else:           # 1 bit a pixel, in columns of 8
            data = self._read(36 + at, width * ((self.height + 7) // 8))
            rows = [[15 * (data[(y // 8) * width + x] >> (y % 8) & 1) for x in range(width)] for y in range(self.height)]
        self.cache[char] = width, rows
        return width, rows

    def measure(self, text):
        return sum(self.glyph(c)[0] for c in text)


class Image:
    """A .bmp file as rows of (red, green, blue, opacity 0-255). mono: drawn in the text color."""

    def __init__(self, path):
        with open(path, "rb") as f:
            data = f.read()
        if data[:2] != b"BM":
            raise ValueError("not a picture")
        start, head, self.width, height, _, depth, packing = struct.unpack_from("<IIiiHHI", data, 10)
        self.height, down = abs(height), height < 0
        if not (0 < self.width <= 4096 and 0 < self.height <= 16384) or packing not in (0, 3):
            raise ValueError("unknown kind of picture")
        self.mono = depth == 1
        stride = (self.width * depth + 31) // 32 * 4
        self.rows = []
        palette = []
        if depth <= 8:
            count = struct.unpack_from("<I", data, 46)[0] or 1 << depth
            palette = [(*data[i:i + 3][::-1], 255) for i in range(14 + head, 14 + head + 4 * count, 4)]
            palette += [(0, 0, 0, 255)] * ((1 << depth) - len(palette))
        for y in range(self.height):
            at = start + stride * (y if down else self.height - 1 - y)
            row = data[at:at + stride]
            if len(row) < stride:
                raise ValueError("cut off")
            if depth == 32:
                pixels = [(row[i + 2], row[i + 1], row[i], row[i + 3]) for i in range(0, self.width * 4, 4)]
            elif depth == 24:
                pixels = [(row[i + 2], row[i + 1], row[i], 255) for i in range(0, self.width * 3, 3)]
            elif depth == 16:
                wide = packing == 3 and struct.unpack_from("<I", data, 58)[0] == 0x7E0
                pixels = []
                for v in struct.unpack_from(f"<{self.width}H", row):
                    r, g, b = (v >> 11, v >> 5 & 63, v & 31) if wide else (v >> 10 & 31, (v >> 5 & 31) * 2, v & 31)
                    pixels.append((r * 255 // 31, g * 255 // 63, b * 255 // 31, 255))
            else:
                per, mask = 8 // depth, (1 << depth) - 1
                pixels = [palette[row[x // per] >> (8 - depth * (x % per + 1)) & mask] for x in range(self.width)]
            self.rows.append(pixels)
        if depth == 32 and len({p[3] for row in self.rows for p in row}) == 1:
            self.rows = [[(*p[:3], 255) for p in row] for row in self.rows]  # opacity isn't used


class Canvas:
    def __init__(self, width, height, color):
        self.width, self.height = width, height
        self.rows = [bytearray(bytes(color) * width) for _ in range(height)]

    def fill(self, x, y, width, height, color):
        x0, x1 = max(0, x), min(self.width, x + width)
        if x1 > x0:
            for row in self.rows[max(0, y):max(0, y + height)]:
                row[x0 * 3:x1 * 3] = bytes(color) * (x1 - x0)

    def copy(self, other, x, y, width, height):
        x0, x1 = max(0, x), min(self.width, x + width)
        for i in range(max(0, y), min(self.height, y + height)):
            self.rows[i][x0 * 3:x1 * 3] = other.rows[i][x0 * 3:x1 * 3]

    def _mix(self, row, at, color, opacity, of):
        if opacity >= of:
            row[at:at + 3] = bytes(color)
        elif opacity > 0:
            for i in range(3):
                row[at + i] = (row[at + i] * (of - opacity) + color[i] * opacity) // of

    def draw(self, image, x, y, clip, text_color, top=0, height=None):
        left, upper, right, lower = clip
        for i in range(height or image.height):
            line = y + i
            if not max(0, upper) <= line < min(self.height, lower) or top + i >= image.height:
                continue
            row = self.rows[line]
            for j, (r, g, b, opacity) in enumerate(image.rows[top + i]):
                at = x + j
                if not max(0, left) <= at < min(self.width, right):
                    continue
                if image.mono:
                    if r + g + b < 384:
                        row[at * 3:at * 3 + 3] = bytes(text_color)
                elif (r, g, b) == (255, 0, 255):
                    continue
                elif (r, g, b) == (0, 255, 255):
                    self._mix(row, at * 3, text_color, opacity, 255)
                else:
                    self._mix(row, at * 3, (r, g, b), opacity, 255)

    def write(self, text, font, x, y, clip, color):
        left, upper, right, lower = clip
        for char in text:
            width, rows = font.glyph(char)
            if x >= right:
                break
            for i, pixels in enumerate(rows):
                if max(0, upper) <= y + i < min(self.height, lower):
                    row = self.rows[y + i]
                    for j, opacity in enumerate(pixels):
                        if opacity and max(0, left) <= x + j < min(self.width, right):
                            self._mix(row, (x + j) * 3, color, opacity, 15)
            x += width


# ---- the skin language

def _split(text, separator):
    """Split at separators that aren't inside parentheses or a condition."""
    parts, depth, start, i = [], 0, 0, 0
    while i < len(text):
        c = text[i]
        if c == "%" and i + 1 < len(text) and text[i + 1] in "%(),<|>;#":
            i += 2
            continue
        if c in "(<":
            depth += 1
        elif c in ")>":
            depth -= 1
        elif c == separator and depth <= 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    return parts + [text[start:]]


def _close(text, at, opening, closing):
    """The position of the bracket that closes the one at `at`."""
    depth, i = 0, at
    while i < len(text):
        if text[i] == "%" and i + 1 < len(text) and text[i + 1] in "%(),<|>;#":
            i += 2
            continue
        if text[i] == opening:
            depth += 1
        elif text[i] == closing:
            depth -= 1
            if not depth:
                return i
        i += 1
    return len(text)


def _parse(text):
    """A line as a list of: text, (tag, parameters), or (tag, parameters, choices)."""
    out, plain, i = [], "", 0
    while i < len(text):
        c = text[i]
        if c != "%":
            plain, i = plain + c, i + 1
            continue
        i += 1
        if i < len(text) and text[i] in "%(),<|>;#":
            plain, i = plain + text[i], i + 1
            continue
        condition = i < len(text) and text[i] == "?"
        i += condition
        tag = next((t for t in TAGS if text.startswith(t, i)), None)
        if tag is None:
            continue
        i += len(tag)
        if plain:
            out.append(plain)
            plain = ""
        parameters = []
        if i < len(text) and text[i] == "(":
            end = _close(text, i, "(", ")")
            parameters, i = [p.strip() for p in _split(text[i + 1:end], ",")], end + 1
        if condition and i < len(text) and text[i] == "<":
            end = _close(text, i, "<", ">")
            out.append((tag, parameters, _split(text[i + 1:end], "|")))
            i = end + 1
        elif not condition:
            out.append((tag, parameters))
    return out + ([plain] if plain else [])


def _color(value, default):
    value = value.strip().lstrip("#")
    return tuple(bytes.fromhex(value)) if re.fullmatch(r"[0-9a-fA-F]{6}", value) else default


class _Viewport:
    def __init__(self, label=None, menu=False, area=None, font=1):
        self.label, self.menu, self.area, self.font = label, menu, area, font
        self.lines = []
        self.foreground = self.background = None


class Renderer:
    def __init__(self, root, settings, files, size):
        self.base = os.path.join(root, ".rockbox")
        self.settings, self.files = settings, files
        self.width, self.height = size
        self.fonts, self.opened, self.images, self.pictures = {}, {}, {}, {}
        self.foreground = _color(settings.get("foreground color", ""), (206, 207, 206))
        self.background = _color(settings.get("background color", ""), (0, 0, 0))
        self.selector = _color(settings.get("line selector start color", ""), (255, 235, 156))
        self.selector_end = _color(settings.get("line selector end color", ""), (181, 142, 0))
        self.selector_text = _color(settings.get("line selector text color", ""), (0, 0, 0))
        self.variables = {}
        self.backdrop = None
        self.shown, self.menu_label = set(), None

    # files

    def _font(self, path):
        if path not in self.opened:
            try:
                self.opened[path] = Font(os.path.join(self.base, self.files[path][0]))
            except (KeyError, OSError, ValueError, struct.error):
                self.opened[path] = None
        return self.opened[path]

    def _image(self, path):
        if path not in self.pictures:
            try:
                self.pictures[path] = Image(os.path.join(self.base, self.files[path][0]))
            except (KeyError, OSError, ValueError, struct.error, IndexError):
                self.pictures[path] = None
        return self.pictures[path]

    def _picture_name(self, name):
        name = name.strip().lower()
        return name[len("/.rockbox/"):] if name.startswith("/.rockbox/") else self.folder + name

    def ui_font(self):
        path = target("font", self.settings.get("font", ""))
        return (path and self._font(path)) or self._font("fonts/15-adobe-helvetica.fnt") \
            or self._font("fonts/12-adobe-helvetica.fnt")

    # values

    def value(self, tag, parameters, options=None):
        """(text, number) of a tag. options: how many choices a condition has."""
        if tag in ("if", "and", "or"):
            yes = self._logic(tag, parameters)
            return ("t" if yes else "", None)
        if tag == "bl" and options is not None:
            limit = max(options, 3)
            return TEXTS[tag], (limit - 2) * BATTERY // 100 + 2
        if tag == "pv" and options is not None:
            return TEXTS[tag], (options - 3) * (VOLUME - QUIETEST - 1) // (-1 - QUIETEST) + 2
        if tag == "St" and parameters:
            value = self.settings.get(parameters[0].lower(), "")
            return ("" if value == "off" else value), None
        if tag == "Sx" and parameters:
            return parameters[0], None
        if tag == "ss" and len(parameters) >= 3:
            text = self.text(parameters[2])
            try:
                start = int(parameters[0])
                length = None if parameters[1] == "-" else int(parameters[1])
            except ValueError:
                return "", None
            return text[start:] if length is None else text[start:start + length], None
        if tag == "vg" and parameters:
            value = self.variables.get(parameters[0], 0)
            return str(value), value
        if tag in ("bl", "pv") and parameters:
            return "", None  # a bar, not a number
        return TEXTS.get(tag, ""), NUMBERS.get(tag)

    def text(self, source):
        return "".join(p if isinstance(p, str) else self.value(*p)[0] for p in _parse(source) if len(p) != 3 or isinstance(p, str))

    def _logic(self, tag, parameters):
        if tag != "if":
            results = [self._truth(p) for p in parameters]
            return all(results) if tag == "and" else any(results)
        if len(parameters) == 1:
            return self._truth(parameters[0])
        if len(parameters) < 3:
            return False
        left, operator, right = parameters[:3]
        a, b = (self._operand(p) for p in (left, right))
        numbers = [re.fullmatch(r"-?\d+", v.strip()) for v in (a, b)]
        if all(numbers):
            a, b = int(a), int(b)
        else:
            a, b = a.lower(), b.lower()
        try:
            return {"=": a == b, "==": a == b, "!=": a != b, ">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[operator]
        except KeyError:
            return False

    def _operand(self, source):
        parts = _parse(source)
        if len(parts) == 1 and not isinstance(parts[0], str):
            text, amount = self.value(*parts[0][:2])
            return str(amount) if amount is not None and not text else text
        return self.text(source)

    def _truth(self, source):
        parts = _parse(source)
        return any(isinstance(p, str) and p.strip() or not isinstance(p, str) and self.value(*p[:2])[0] for p in parts)

    def _choice(self, tag, parameters, choices):
        text, amount = self.value(tag, parameters, len(choices))
        if amount is None:
            index = 1 if text else (0 if len(choices) == 1 else len(choices))
        else:
            index = amount if 1 <= amount <= len(choices) else len(choices)
        return choices[index - 1] if index else ""

    # structure

    def _place(self, parameters):
        """x, y, width, height, font of a viewport."""
        values = []
        for i in range(4):
            whole = self.width if i % 2 == 0 else self.height
            raw = parameters[i] if i < len(parameters) else "-"
            if raw.endswith("%"):
                values.append(round(whole * float(raw[:-1]) / 100))
            else:
                values.append(None if raw in ("-", "") else int(raw))
        x, y, width, height = values
        x = 0 if x is None else x + self.width if x < 0 else x
        y = 0 if y is None else y + self.height if y < 0 else y
        width = self.width - x if width is None else width + self.width - x if width < 0 else width
        height = self.height - y if height is None else height + self.height - y if height < 0 else height
        font = parameters[4] if len(parameters) > 4 else "-"
        return (x, y, width, height), 1 if font in ("-", "") else int(font)

    def _load(self, skin):
        """Split a skin into its viewports."""
        with open(os.path.join(self.base, self.files[skin][0]), encoding="utf-8", errors="replace") as f:
            lines = f.read().replace("\r", "").split("\n")
        viewports = [_Viewport(area=(0, 0, self.width, self.height))]
        for line in lines:
            line = line.lstrip()
            if line.startswith("#"):
                continue
            opening = re.match(r"%(Vl|Vi|V)\(", line)
            if opening:
                end = _close(line, opening.end() - 1, "(", ")")
                parameters = [p.strip() for p in _split(line[opening.end():end], ",")]
                label = parameters.pop(0) if opening[1] != "V" else None
                area, font = self._place(parameters)
                viewports.append(_Viewport(label, opening[1] == "Vi", area, font))
                line = line[end + 1:]
                if not line:
                    continue
            viewports[-1].lines.append(line)
        return viewports

    def _settle(self, viewports):
        """Load what the skin uses and find out which of its viewports show."""
        for viewport in viewports:
            for line in viewport.lines:
                for tag, inside in re.findall(r"%(xl|Fl|X)\(([^)]*)\)", line):
                    p = [s.strip() for s in inside.split(",")]
                    if tag == "Fl" and len(p) > 1 and p[0].isdigit():
                        self.fonts[int(p[0])] = "fonts/" + p[1].lower()
                    elif tag == "X" and p[0] not in ("d", "-"):
                        self.backdrop = self._picture_name(p[0])
                    elif tag == "X":
                        self.backdrop = None
                    elif tag == "xl" and len(p) > 1:
                        spot = [int(v) if re.fullmatch(r"-?\d+", v) else 0 for v in p[2:5]] + [0, 0, 1][len(p[2:5]):]
                        self.images[p[0]] = (self._picture_name(p[1]), spot[0], spot[1], max(1, spot[2]))
        for _ in range(3):  # one may turn on another
            before = set(self.shown), self.menu_label
            for viewport in viewports:
                if viewport.label is None or viewport.label in self.shown or viewport.menu:
                    for line in viewport.lines:
                        self._run(_split(line, ";")[0], lambda *_: None)
            if (self.shown, self.menu_label) == before:
                break

    def _run(self, line, draw):
        """Go through a line, choosing in its conditions; draw(part) for each text and tag."""
        for part in _parse(line):
            if isinstance(part, str):
                draw(part)
            elif len(part) == 3:
                self._run(self._choice(*part), draw)
            elif part[0] == "Vd" and part[1]:
                self.shown.add(part[1][0])
            elif part[0] == "VI" and part[1]:
                self.menu_label = part[1][0]
            elif part[0] == "vs" and len(part[1]) >= 3:
                name, how, amount = part[1][:3]
                if re.fullmatch(r"-?\d+", amount) and (how == "set" or name not in self.variables):
                    self.variables[name] = int(amount)
            else:
                draw(part)

    # drawing

    def _draw_viewport(self, canvas, wallpaper, viewport):
        x, y, width, height = viewport.area
        font = self._font(self.fonts[viewport.font]) if viewport.font in self.fonts else self.ui_font()
        colors = {"f": self.foreground, "b": None}
        for line in viewport.lines:
            for tag, value in re.findall(r"^\s*%V([fb])\(([^)]*)\)", line) + re.findall(r"%V([fb])\(([^)]*)\)", line):
                colors[tag] = _color(value, colors[tag])
        viewport.foreground, viewport.background = colors["f"], colors["b"]
        # A wallpaper shows through instead of the background color. With %VB
        # the viewport becomes part of the wallpaper itself.
        behind = any("%VB" in line for line in viewport.lines)
        surface = wallpaper if behind else canvas
        if behind or not self.papered:
            surface.fill(x, y, width, height, viewport.background or self.background)
            self.papered = self.papered or behind
        else:
            canvas.copy(wallpaper, x, y, width, height)
        if not viewport.menu and font:
            self._draw_lines(surface, viewport, font)
        if behind:
            canvas.copy(wallpaper, x, y, width, height)

    def _draw_lines(self, canvas, viewport, font):
        x, y, width, height = viewport.area
        clip = (x, y, x + width, y + height)
        at = y
        for line in viewport.lines:
            source = next((s for s in _split(line, ";") if not re.match(r"\s*%t\(0\)", s)), "")
            columns, side, quiet = {"l": "", "c": "", "r": ""}, "l", True

            def draw(part, top=at):
                nonlocal side, quiet
                if isinstance(part, str):
                    columns[side] += part
                    quiet = quiet and not part.strip()
                    return
                tag, parameters = part
                quiet = quiet and tag in QUIET
                if tag in ("al", "aL", "ax", "ac", "ar", "aR"):
                    side = {"c": "c", "r": "r", "R": "r"}.get(tag[1], "l")
                elif tag == "xd" and parameters:
                    self._draw_image(canvas, viewport, clip, parameters)
                elif tag == "x" and len(parameters) >= 2:
                    image = self._image(self._picture_name(parameters[1]))
                    spot = [int(v) if re.fullmatch(r"-?\d+", v) else 0 for v in parameters[2:4]] + [0, 0]
                    if image:
                        canvas.draw(image, x + spot[0], y + spot[1], clip, viewport.foreground)
                elif tag == "dr" and len(parameters) >= 4:
                    self._draw_box(canvas, viewport, parameters)
                elif tag in ("pv", "bl") and parameters:
                    self._draw_bar(canvas, viewport, parameters, top,
                                   BATTERY / 100 if tag == "bl" else (VOLUME - QUIETEST) / -QUIETEST)
                else:
                    columns[side] += self.value(tag, parameters)[0]

            self._run(source, draw)
            for side, text in columns.items():
                if text.strip() and at < y + height:
                    room = width - font.measure(text)
                    left = {"l": 0, "c": max(0, room // 2), "r": max(0, room)}[side]
                    canvas.write(text, font, x + left, at, clip, viewport.foreground)
            if not quiet or not line.strip():
                at += font.height

    def _draw_image(self, canvas, viewport, clip, parameters):
        name, part = parameters[0], 0
        if name not in self.images and len(name) == 2 and name[0] in self.images:  # the old way: %xd(Aa)
            name, part = name[0], ord(name[1].lower()) - ord("a")
        if name not in self.images:
            return
        path, x, y, count = self.images[name]
        if len(parameters) > 1:
            offset = int(parameters[2]) if len(parameters) > 2 and re.fullmatch(r"-?\d+", parameters[2]) else 0
            if re.fullmatch(r"\d+", parameters[1]):
                part = int(parameters[1]) - 1 + offset
            else:
                tag = _parse(parameters[1])
                if not tag or isinstance(tag[0], str):
                    return
                text, amount = self.value(*tag[0][:2], count)
                part = (amount if amount is not None else 1 if text else 2) - 1 + offset
        image = self._image(path)
        if image and 0 <= part < count:
            height = image.height // count
            canvas.draw(image, viewport.area[0] + x, viewport.area[1] + y, clip, viewport.foreground,
                        top=part * height, height=height)

    def _draw_box(self, canvas, viewport, parameters):
        x, y, width, height = viewport.area
        values = []
        for i, raw in enumerate(parameters[:4]):
            whole = width if i % 2 == 0 else height
            values.append(whole - (values[i - 2] if i > 1 else 0) if raw == "-" else round(whole * float(raw[:-1]) / 100)
                          if raw.endswith("%") else int(raw))
        color = _color(parameters[4], viewport.foreground) if len(parameters) > 4 else viewport.foreground
        canvas.fill(x + values[0], y + values[1], min(values[2], width - values[0]), min(values[3], height - values[1]), color)

    def _draw_bar(self, canvas, viewport, parameters, top, share):
        x, y, width, height = viewport.area
        spot = [int(v) if re.fullmatch(r"-?\d+", v) else None for v in (parameters[:4] + ["-"] * 4)[:4]]
        left, down = spot[0] or 0, top - y if spot[1] is None else spot[1]
        wide, high = spot[2] or width - left, spot[3] or 6
        words = [p.strip() for p in parameters[4:]]
        names = [w for w in words if w.lower().endswith(".bmp")]
        image = self.images.get(names[0], [self._picture_name(names[0])])[0] if names else None
        if image is None and "image" in words and words.index("image") + 1 < len(words):
            image = self.images.get(words[words.index("image") + 1], [None])[0]
        if "backdrop" in words and words.index("backdrop") + 1 < len(words):
            behind = self.images.get(words[words.index("backdrop") + 1])
            if behind and self._image(behind[0]):
                canvas.draw(self._image(behind[0]), x + left, y + down, (x + left, y, x + left + wide, y + height),
                            viewport.foreground)
        filled = (x + left, y, x + left + round(wide * share), y + height)
        if image and self._image(image):
            canvas.draw(self._image(image), x + left, y + down, filled, viewport.foreground)
        elif not image:
            canvas.fill(x + left, y + down, round(wide * share), high, viewport.foreground)

    def _draw_menu(self, canvas, viewport):
        x, y, width, height = viewport.area
        font = self.ui_font()
        if not font or width < 8 or height < font.height:
            return
        foreground = viewport.foreground or self.foreground
        clip = (x, y, x + width, y + height)
        icons = None
        if self.settings.get("show icons", "on") != "off":
            icons = self._image(target("iconset", self.settings.get("iconset", "")) or "icons/tango_icons.16x16.bmp")
        icon_height = icons.height // 32 if icons else 0
        line = max(font.height, icon_height)
        kind = self.settings.get("selector type", "bar (gradient)")
        for i, (text, icon) in enumerate(MENU):
            top = y + i * line
            if top + line > y + height:
                break
            color, left = foreground, x
            if i == 0 and kind.startswith("bar"):
                if "inverse" in kind:
                    canvas.fill(x, top, width, line, foreground)
                    color = viewport.background or self.background
                else:
                    for row in range(line):
                        mix = row / max(1, line - 1) if "gradient" in kind else 0
                        shade = tuple(round(a + (b - a) * mix) for a, b in zip(self.selector, self.selector_end))
                        canvas.fill(x, top + row, width, 1, shade)
                    color = self.selector_text
            if icons and icon_height:
                canvas.draw(icons, left + 1, top + (line - icon_height) // 2, clip, color, top=icon * icon_height,
                            height=icon_height)
                left += icons.width + 2
            canvas.write(text, font, left, top + (line - font.height) // 2, clip, color)

    def render(self):
        """The screen as (width, height, RGB bytes)."""
        try:
            viewports = []
            skin = target("sbs", self.settings.get("sbs", ""))
            if skin in self.files:
                self.folder = os.path.splitext(skin)[0] + "/"
                viewports = self._load(skin)
                self._settle(viewports)
            wallpaper = Canvas(self.width, self.height, self.background)
            path = self.backdrop or target("backdrop", self.settings.get("backdrop", ""))
            self.papered = bool(path and self._image(path))
            if self.papered:
                self._image(path).mono = False  # as a wallpaper it keeps its colors
                wallpaper.draw(self._image(path), 0, 0, (0, 0, self.width, self.height), self.foreground)
            canvas = Canvas(self.width, self.height, self.background)
            canvas.copy(wallpaper, 0, 0, self.width, self.height)

            menu = next((v for v in viewports if v.menu and v.label == self.menu_label), None) \
                or next((v for v in viewports if v.menu and v.label == "-"), None)
            for viewport in viewports:
                if viewport.label is None and len(viewports) > 1 and viewport is viewports[0]:
                    continue  # only settings before the first viewport
                if viewport.label is None or viewport.label in self.shown and not viewport.menu:
                    self._draw_viewport(canvas, wallpaper, viewport)
            menu = menu or self._plain_menu()
            self._draw_viewport(canvas, wallpaper, menu)
            self._draw_menu(canvas, menu)
            return self.width, self.height, b"".join(canvas.rows)
        finally:
            for font in self.opened.values():
                if font:
                    font.close()

    def _plain_menu(self):
        area = (0, 0, self.width, self.height)
        value = self.settings.get("ui viewport", "-")
        if value not in ("", "-"):
            try:
                area = self._place([p.strip() for p in value.split(",")])[0]
            except ValueError:
                pass
        elif self.settings.get("statusbar", "top") == "top":
            area = (0, 8, self.width, self.height - 8)
        return _Viewport(menu=True, area=area)


def render(root, theme, files, size=(320, 240)):
    """A picture of the theme, or of its colors alone if its skin can't be drawn."""
    try:
        return Renderer(root, theme.settings, files, size).render()
    except (OSError, ValueError, KeyError, IndexError, struct.error, RecursionError, TypeError, AttributeError):
        settings = {k: v for k, v in theme.settings.items() if k not in ("sbs", "ui viewport")}
        try:
            return Renderer(root, settings, files, size).render()
        except (OSError, ValueError, KeyError, IndexError, struct.error, TypeError, AttributeError):
            return None
