"""Rockbox's equalizer: ten filters, their curve, and presets.

A preset is a file with the same lines as config.cfg, in .rockbox/eqs, where Rockbox looks
for them too (Settings → Sound → Equalizer → Browse EQ Presets).
"""
import cmath
import math
import os

from .options import BAND_DEFAULTS, BANDS, OPTIONS
from .themes import parse, write_file

FOLDER = ".rockbox/eqs"
RATE = 44100
KEYS = ("eq enabled", "eq precut", *BANDS)
GAIN, LOWEST, HIGHEST = 240, 20, 22040      # Rockbox's limits; gains are in tenths of a dB, Q in tenths

# gains in dB of the ten bands at their usual frequencies
BUILT_IN = {
    "Flat": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    "More Bass": (6, 5, 4, 2, 0, 0, 0, 0, 0, 0),
    "Less Bass": (-6, -5, -3, -1, 0, 0, 0, 0, 0, 0),
    "More Treble": (0, 0, 0, 0, 0, 0, 1, 3, 5, 6),
    "Less Treble": (0, 0, 0, 0, 0, 0, -1, -3, -5, -6),
    "Quiet Listening": (6, 4, 1, 0, -1, -1, 0, 1, 3, 5),
    "Voices": (-4, -3, -1, 1, 3, 4, 3, 1, 0, -2),
    "Rock": (4, 3, 2, 0, -1, -1, 1, 2, 3, 3),
    "Electronic": (5, 4, 1, 0, -2, 1, 0, 1, 3, 4),
    "Acoustic": (3, 3, 2, 1, 1, 1, 2, 2, 2, 1),
    "Classical": (3, 2, 1, 0, 0, 0, -1, 1, 2, 3),
}


def band(text):
    """(frequency, Q in tenths, gain in tenths of a dB)"""
    return tuple(int(part) for part in text.split(","))


def write_band(frequency, q, gain):
    return f"{min(max(round(frequency), LOWEST), HIGHEST)}, {min(max(round(q), 1), 64)}, {min(max(round(gain), -GAIN), GAIN)}"


def built_in(name):
    """The settings of a preset that comes with the app"""
    gains = BUILT_IN[name]
    settings = {key: write_band(*band(default)[:2], gain * 10) for key, default, gain in zip(BANDS, BAND_DEFAULTS, gains)}
    # as much room as the highest band needs, so that nothing distorts
    return {"eq enabled": "on" if any(gains) else "off", "eq precut": str(max(0, *gains) * 10), **settings}


def _filter(kind, frequency, q, gain):
    """The transfer function of one filter (after Robert Bristow-Johnson's cookbook, as in Rockbox)"""
    a = 10 ** (gain / 400)
    w = 2 * math.pi * min(frequency, RATE / 2 - 1) / RATE
    alpha, cos = math.sin(w) / (2 * max(q, 1) / 10), math.cos(w)
    if kind == "peak":
        b, c = (1 + alpha * a, -2 * cos, 1 - alpha * a), (1 + alpha / a, -2 * cos, 1 - alpha / a)
    else:
        sign, root = (1 if kind == "low" else -1), 2 * math.sqrt(a) * alpha
        b = (a * ((a + 1) - sign * (a - 1) * cos + root), sign * 2 * a * ((a - 1) - sign * (a + 1) * cos),
             a * ((a + 1) - sign * (a - 1) * cos - root))
        c = ((a + 1) + sign * (a - 1) * cos + root, -sign * 2 * ((a - 1) + sign * (a + 1) * cos),
             (a + 1) + sign * (a - 1) * cos - root)
    return b, c


def curve(bands, frequencies):
    """How much louder each frequency gets, in dB. bands: as in config.cfg"""
    filters = [_filter("low" if i == 0 else "high" if i == len(bands) - 1 else "peak", *band(text))
               for i, text in enumerate(bands) if band(text)[2]]
    result = []
    for frequency in frequencies:
        z = cmath.exp(-2j * math.pi * frequency / RATE)
        level = 0
        for b, c in filters:
            level += 20 * math.log10(max(abs((b[0] + b[1] * z + b[2] * z * z) / (c[0] + c[1] * z + c[2] * z * z)), 1e-6))
        result.append(level)
    return result


# ---- presets on the iPod

def saved(root):
    """name -> settings"""
    presets = {}
    try:
        names = sorted(os.listdir(os.path.join(root, FOLDER)), key=str.casefold)
    except OSError:
        return {}
    for name in names:
        if not name.lower().endswith(".cfg") or name.startswith("."):
            continue
        try:
            with open(os.path.join(root, FOLDER, name), encoding="utf-8", errors="replace") as f:
                found = parse(f.read())
        except OSError:
            continue
        if any(key in found for key in KEYS):
            presets[name[:-4]] = {key: OPTIONS[key].clean(found[key]) if key in found else OPTIONS[key].default for key in KEYS}
    return presets


def save(root, name, settings):
    lines = [f"{key}: {settings[key]}\r\n" for key in KEYS]
    write_file(os.path.join(root, FOLDER, name + ".cfg"), "".join(lines).encode())


def delete(root, name):
    os.unlink(os.path.join(root, FOLDER, name + ".cfg"))
