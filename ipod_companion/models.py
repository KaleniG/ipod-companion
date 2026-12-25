"""What each iPod is made of. The keys are Rockbox's names for the models."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Model:
    name: str
    generation: str = ""
    year: str = ""
    display: str = ""
    audio: str = ""

    @property
    def screen(self):
        """(width, height) in pixels, or None"""
        size = re.search(r"(\d+) × (\d+)", self.display)
        return (int(size[1]), int(size[2])) if size else None


MODELS = {
    "ipod1g2g": Model("iPod", "1st or 2nd generation", "2001–2002", "2.0″ monochrome, 160 × 128", "Wolfson WM8721"),
    "ipod3g": Model("iPod", "3rd generation", "2003", "2.0″ monochrome, 160 × 128", "Wolfson WM8731"),
    "ipod4g": Model("iPod", "4th generation", "2004", "2.0″ monochrome, 160 × 128", "Wolfson WM8975"),
    "ipodcolor": Model("iPod Photo", "4th generation", "2004–2005", "2.0″ color, 220 × 176", "Wolfson WM8975"),
    "ipodmini1g": Model("iPod mini", "1st generation", "2004", "1.67″ monochrome, 138 × 110", "Wolfson WM8731"),
    "ipodmini2g": Model("iPod mini", "2nd generation", "2005", "1.67″ monochrome, 138 × 110", "Wolfson WM8711"),
    "ipodvideo": Model("iPod Video", "5th generation", "2005–2007", "2.5″ color, 320 × 240", "Wolfson WM8758"),
    "ipod6g": Model("iPod Classic", "6th or 7th generation", "2007–2014", "2.5″ color, 320 × 240", "Cirrus Logic CS42L55"),
    "ipodnano1g": Model("iPod nano", "1st generation", "2005", "1.5″ color, 176 × 132", "Wolfson WM8975"),
    "ipodnano2g": Model("iPod nano", "2nd generation", "2006", "1.5″ color, 176 × 132", "Wolfson WM8975"),
    "ipodnano3g": Model("iPod nano", "3rd generation", "2007", "2.0″ color, 320 × 240"),
    "ipodnano4g": Model("iPod nano", "4th generation", "2008", "2.0″ color, 240 × 320"),
    "ipodnano5g": Model("iPod nano", "5th generation", "2009", "2.2″ color, 240 × 376"),
    "ipodnano6g": Model("iPod nano", "6th generation", "2010", "1.54″ color, 240 × 240"),
    "ipodnano7g": Model("iPod nano", "7th generation", "2012", "2.5″ color, 240 × 432"),
}

# The 80 GB "5.5" iPod Video has 64 MB of memory and is the only one whose disk
# uses 2048-byte sectors. The others can't be told apart over USB.
LATE_2006 = Model("iPod Video", "5.5 generation", "2006", "2.5″ color, 320 × 240", "Wolfson WM8758")


def identify(target, memory_mb=0, sector_size=0):
    if target == "ipodvideo" and memory_mb == 64 and sector_size == 2048:
        return LATE_2006
    return MODELS.get(target, Model("iPod"))


# Rockbox's names for what a model can do -> ours, in the order they are shown
FEATURES = [
    ("lcd_color", "Color Screen"),
    ("albumart", "Album Art"),
    ("tagcache", "Music Library"),
    ("crossfade", "Crossfade"),
    ("pitchscreen", "Speed and Pitch"),
    ("rtc", "Clock"),
    ("alarm", "Wake-Up Alarm"),
    ("radio", "FM Radio with Apple’s Remote"),
    ("recording_linein", "Line-In Recording with a Dock Accessory"),
    ("usb_hid", "PC Remote Control over USB"),
]


def feature_names(flags):
    return [name for flag, name in FEATURES if flag in flags]
