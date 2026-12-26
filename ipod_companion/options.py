"""Rockbox's settings: what each one is called, does and accepts.

For Rockbox 4.0 on an iPod Video, from its apps/settings_list.c. The names in quotes are
the ones in config.cfg. tests/rockbox-4.0.json has the same facts taken from the source, and
the tests compare them. Not in here: recording, radio, level meters and voice, which this app
leaves out, and "usb mode", because with "charge" the iPod doesn't show up on computers.
"""
import re
from dataclasses import dataclass, field

SWITCH, CHOICE, NUMBER, FLAGS, COLOR, FILE, FOLDER, FOLDERS, ORDER, QUICK, BAND = (
    "switch", "choice", "number", "flags", "color", "file", "folder", "folders", "order", "quick", "band")
LONGEST_LINE = 126          # bytes; Rockbox reads no more of a line in config.cfg


@dataclass
class Option:
    key: str                # in config.cfg
    title: str
    kind: str
    default: str            # as written in config.cfg
    note: str = ""
    values: list = field(default_factory=list)  # (as written, for the user)
    low: float = 0
    high: float = 0
    step: float = 1
    scale: int = 1          # what is written is this many times what is shown
    unit: str = ""
    advanced: bool = False
    warning: str = ""
    folder: str = ""        # for files: where they are, and what they end with
    ending: str = ""

    def clean(self, text):
        """A value from config.cfg the way it is compared, or the default when Rockbox can't use it."""
        text = (text or "").strip()
        if self.kind in (SWITCH, CHOICE):
            return next((v for v, _ in self.values if v.lower() == text.lower()), self.default)
        if self.kind in (NUMBER, FLAGS):
            match = re.match(r"-?\d+", text)
            value = int(match[0]) if match else int(self.default)
            return str(value if self.kind == FLAGS else min(max(value, int(self.low)), int(self.high)))
        if self.kind == COLOR:
            return text.lower() if re.fullmatch(r"[0-9a-fA-F]{6}", text) else self.default
        if self.kind == BAND:
            parts = re.findall(r"-?\d+", text)
            return ", ".join(str(int(p)) for p in parts) if len(parts) == 3 else self.default
        if self.kind == ORDER:
            return write_main_menu(main_menu(text))
        return text or self.default

    def show(self, value):
        """A value for the user"""
        if self.values:
            return next((label for v, label in self.values if v == value), value)
        if self.kind == NUMBER:
            number = int(value) / self.scale
            return f"{number:g}{' ' if self.unit and self.unit != '%' else ''}{self.unit}"
        if self.kind == FILE:
            return "None" if value in ("", "-") else re.sub(r"\.\w+$", "", value.rsplit("/", 1)[-1])
        if self.kind == COLOR:
            return "#" + value
        return value


def switch(key, title, default, note="", **more):
    return Option(key, title, SWITCH, "on" if default else "off", note, [("on", "On"), ("off", "Off")], **more)


def choice(key, title, default, values, note="", **more):
    """values: "written=Shown, …", or only the first when it is the same with a capital"""
    pairs = []
    for value in re.split(r"(?<!\\), ", values):  # a comma in a label is written "\\,"
        written, _, shown = value.replace("\\,", ",").partition("=")
        pairs.append((written, shown or written[:1].upper() + written[1:]))
    return Option(key, title, CHOICE, default, note, pairs, **more)


def number(key, title, default, low, high, unit="", note="", step=1, scale=1, **more):
    return Option(key, title, NUMBER, str(default), note, low=low, high=high, step=step, scale=scale, unit=unit, **more)


def file(key, title, default, folder, ending, note="", **more):
    return Option(key, title, FILE, default, note, folder=folder, ending=ending, **more)


def _time(seconds):
    if seconds < 60:
        return f"{seconds} second{'' if seconds == 1 else 's'}"
    minutes = seconds / 60
    return f"{minutes:g} minute{'' if minutes == 1 else 's'}" if minutes < 60 else f"{minutes / 60:g} hour{'' if minutes == 60 else 's'}"


_TIMES = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 20, 25, 30, 45, 60, 90, 120, 180, 240, 300, 600, 900)


def seconds(first, count):
    """The times Rockbox offers, after two that mean something else"""
    return first + "".join(f", {t}={_time(t)}" for t in _TIMES[:count - 2])


def fade(count):
    return "off" + "".join(f", {t}={t / 1000:g} s" for t in (100, 200, 300, 500, 1000, 2000, 3000, 5000, 10000)[:count - 1])


STRENGTH = "off, weak, moderate, strong"
A = {"advanced": True}

SOUND = (
    ("Volume and Tone", (
        number("volume limit", "Maximum Volume", 6, -90, 6, "dB", "The volume can’t be turned up any further"),
        number("bass", "Bass", 0, -12, 12, "dB"),
        number("treble", "Treble", 0, -12, 12, "dB"),
        number("balance", "Balance", 0, -100, 100, "%", "Below zero is left, above zero is right"),
        number("bass cutoff", "Bass Cutoff", 1, 1, 4, note="Which tones count as bass: 1 is only the lowest", **A),
        number("treble cutoff", "Treble Cutoff", 1, 1, 4, note="Which tones count as treble", **A),
        choice("volume adjustment mode", "Volume Steps", "direct", "direct=The same in dB, perceptual=Sound equally large",
               "What one step of the wheel does", **A),
        number("perceptual volume step count", "Number of Volume Steps", 50, 10, 100, step=5,
               note="When the steps sound equally large", **A),
    )),
    ("Stereo", (
        choice("channels", "Channels", "stereo", "stereo, mono, custom=Custom width, mono left=Only the left one, "
               "mono right=Only the right one, karaoke=Karaoke\\, without most voices"),
        number("stereo_width", "Stereo Width", 100, 0, 250, "%", "When the channels are set to a custom width", step=5),
        choice("crossfeed", "Crossfeed", "off", "off, meier=Simple (Meier), custom",
               "Lets each ear hear a little of the other channel, which is less tiring with headphones"),
        number("crossfeed direct gain", "Crossfeed Direct Gain", -15, -60, 0, "dB", step=5, scale=10, **A),
        number("crossfeed cross gain", "Crossfeed Cross Gain", -60, -120, -30, "dB", step=5, scale=10, **A),
        number("crossfeed hf attenuation", "Crossfeed High-Frequency Attenuation", -160, -240, -60, "dB", step=5, scale=10, **A),
        number("crossfeed hf cutoff", "Crossfeed High-Frequency Cutoff", 700, 500, 2000, "Hz", step=100, **A),
    )),
    ("Songs That Differ in Volume", (
        choice("replaygain type", "ReplayGain", "track shuffle", "off, track=Each song, album=Each album, "
               "track shuffle=Each song when shuffled\\, otherwise each album",
               "Makes songs equally loud, if their files say how loud they are"),
        switch("replaygain noclip", "Prevent Clipping", False, "Lowers songs that would distort"),
        number("replaygain preamp", "Pre-Amplification", 0, -120, 120, "dB", step=5, scale=10, **A),
    )),
    ("Effects", (
        number("pbe", "Bass Enhancement", 0, 0, 100, "%", "Makes bass stand out without only turning it up", step=25),
        number("pbe precut", "Bass Enhancement Precut", -25, -45, 0, "dB", scale=10, **A),
        choice("afr enabled", "Fatigue Reduction", "off", STRENGTH, "Softens the tones that tire the ears most"),
        choice("surround enabled", "Surround", "off", "off, 5=5 ms, 8=8 ms, 10=10 ms, 15=15 ms, 30=30 ms",
               "Widens the sound with a short delay"),
        number("surround balance", "Surround Balance", 35, 0, 99, "%", **A),
        number("surround_fx1", "Surround Upper Frequency", 3400, 600, 8000, "Hz", step=200, **A),
        number("surround_fx2", "Surround Lower Frequency", 320, 40, 400, "Hz", step=40, **A),
        switch("side only", "Surround on the Sides Only", False, **A),
        number("surround mix", "Surround Mix", 50, 0, 100, "%", step=5, **A),
        number("compressor threshold", "Compressor", 0, -24, 0, "dB",
               "Makes quiet parts louder and loud parts quieter. 0 turns it off", step=3),
        choice("compressor makeup gain", "Compressor Makeup Gain", "auto", "off, auto=Automatic", **A),
        choice("compressor ratio", "Compressor Ratio", "4:1", "2:1, 4:1, 6:1, 10:1, limit", **A),
        choice("compressor knee", "Compressor Knee", "soft knee", "hard knee=Hard, soft knee=Soft", **A),
        number("compressor attack time", "Compressor Attack", 5, 0, 30, "ms", step=5, **A),
        number("compressor release time", "Compressor Release", 500, 100, 1000, "ms", step=100, **A),
    )),
    ("Output", (
        switch("lineout", "Dock Line Out", True, "Sound through the dock connector"),
        choice("playback frequency", "Playback Frequency", "auto", "auto=Automatic, 44100=44.1 kHz, 48000=48 kHz", **A),
        switch("dithering enabled", "Dithering", False, "Hides rounding errors of songs with more than 16 bits", **A),
        switch("timestretch enabled", "Timestretch", False, "Allows changing the speed without the pitch"),
        switch("Semitone pitch change", "Pitch in Semitones", False, "On the pitch screen", **A),
        switch("Timestretch mode", "Pitch Screen Changes Speed", False, "On the pitch screen", **A),
    )),
)

BANDS = ("eq low shelf filter", *(f"eq peak filter {n}" for n in range(1, 9)), "eq high shelf filter")
BAND_DEFAULTS = ("32, 7, 0", "64, 10, 0", "125, 10, 0", "250, 10, 0", "500, 10, 0", "1000, 10, 0", "2000, 10, 0", "4000, 10, 0",
                 "8000, 10, 0", "16000, 7, 0")
EQUALIZER = (
    ("Equalizer", (
        switch("eq enabled", "Equalizer", False),
        number("eq precut", "Precut", 0, 0, 240, "dB", "Lowers everything first, so that raised bands don’t distort", step=1,
               scale=10),
        *(Option(key, f"Equalizer Band {i}", BAND, default) for i, (key, default) in enumerate(zip(BANDS, BAND_DEFAULTS), 1)),
    )),
)

PLAYBACK = (
    ("Order", (
        switch("shuffle", "Shuffle", False),
        choice("repeat", "Repeat", "off", "off, all, one, shuffle=All\\, shuffled again each time"
               + ", ab=Between two points"),
        choice("single mode", "Stop After", "off", "off=Never, track=Each song, album=Each album, album artist=Each album artist, "
               "artist=Each artist, composer=Each composer, work=Each work, genre=Each genre"),
        switch("play selected", "Play the Selected Song First", True, "When a shuffled list starts"),
        choice("folder navigation", "Go On With the Next Folder", "off", "off, on, random", "When a folder has ended"),
        switch("constrain next folder", "Stay in the Start Folder", False, "When going on with the next folder", **A),
        switch("party mode", "Party Mode", False, "Songs can only be added, not skipped or stopped", **A),
    )),
    ("Between Songs", (
        choice("crossfade", "Crossfade", "off", "off, auto track change=When a song ends, man track skip=When you skip, "
               "shuffle=When shuffled, shuffle or man track skip=When shuffled or skipped, always"),
        number("crossfade fade in duration", "Crossfade Fade-In", 2, 0, 15, "s"),
        number("crossfade fade out duration", "Crossfade Fade-Out", 2, 0, 15, "s"),
        number("crossfade fade in delay", "Crossfade Fade-In Delay", 0, 0, 7, "s", **A),
        number("crossfade fade out delay", "Crossfade Fade-Out Delay", 0, 0, 7, "s", **A),
        choice("crossfade fade out mode", "Crossfade Style", "crossfade", "crossfade, mix=Mix without fading out", **A),
        switch("volume fade", "Fade on Stop and Pause", True),
        choice("beep", "Beep When Skipping", "off", STRENGTH),
        choice("album art", "Covers", "prefer embedded", "off, prefer embedded=From the song first, "
               "prefer image file=From a picture in the folder first"),
    )),
    ("Skipping and Winding", (
        choice("skip length", "Skipping Moves By", "track", seconds("track=A whole song, outro=To the end of the song", 25)),
        switch("prevent track skip", "Never Skip to Another Song", False, "When skipping moves by a time"),
        switch("rewind across tracks", "Rewind Into the Previous Song", False),
        number("scan min step", "Smallest Winding Step", 1, 1, 60, "s"),
        choice("seek acceleration", "Winding Speeds Up", "normal", "very fast=Very quickly, fast=Quickly, normal, slow=Slowly, "
               "very slow=Very slowly"),
        switch("cuesheet support", "Cue Sheets", False, "Splits long files with a .cue file into songs"),
    )),
    ("Pausing and Resuming", (
        choice("pause on headphone unplug", "When Headphones Are Unplugged", "off", "off=Play on, pause, "
               "pause and resume=Pause and play on when plugged in"),
        switch("disable autoresume if phones not present", "Start Only With Headphones", False,
               "Doesn’t play on at startup without them"),
        number("rewind duration on pause", "Rewind When Pausing", 0, 0, 15, "s"),
        number("resume rewind", "Rewind When Resuming", 0, 0, 60, "s", step=5),
        switch("autoresume enable", "Remember Where Each Song Stopped", False, "For podcasts and audiobooks. Needs the database"),
        choice("autoresume next track", "Resume the Next Song Too", "never", "never, all=Always, custom=Only in some folders", **A),
        Option("autoresume next track paths", "Folders to Resume In", FOLDERS, "/podcast:/podcasts", **A),
        number("delay before resume", "Wait Before Resuming", 5, 5, 30, "s", "After startup, for accessories", step=5, **A),
    )),
    ("Technical", (
        choice("antiskip", "Anti-Skip Buffer", "5", "5=5 seconds, 15=15 seconds, 30=30 seconds, 60=1 minute, 120=2 minutes, "
               "180=3 minutes, 300=5 minutes, 600=10 minutes", "Music kept ready in memory. Little use with a memory card", **A),
        switch("play log", "Keep a Log of Played Songs", False, "For scrobbling, for example to Last.fm", **A),
    )),
)

CODEPAGES = ("utf-8=Unicode (UTF-8), iso8859-1=Western (ISO), cp1252=Western (Windows), iso8859-2=Central European (ISO), "
             "cp1250=Central European (Windows), iso8859-7=Greek, iso8859-8=Hebrew, cp1251=Cyrillic, iso8859-11=Thai, cp1256=Arabic, "
             "iso8859-9=Turkish, sjis=Japanese, gb2312=Simplified Chinese, big5=Traditional Chinese, ksx1001=Korean")
LIBRARY = (
    ("Music Library", (
        switch("tagcache_autoupdate", "Find New Songs by Itself", False, "Whenever Rockbox starts. When it is on, the iPod asks to "
               "reboot after you added songs. When it is off, choose Settings → General Settings → Database → Update Now"),
        choice("tagcache_ram", "Keep the Database in Memory", "off", "off, on, quick=On\\, without checking the files",
               "Makes browsing faster"),
        switch("gather runtime data", "Count How Often Songs Are Played", False, "Needed for lists like Most Played"),
        Option("database scan paths", "Folders to Search for Music", FOLDERS, "/", **A),
        Option("database path", "Where the Database Is Kept", FOLDER, "/.rockbox", advanced=True,
               warning="This app doesn’t find a database anywhere else"),
    )),
    ("Files", (
        choice("show files", "Show Files", "supported", "all, supported=What Rockbox can open, music=Only music, playlists=Only playlists"),
        choice("show filename exts", "Show File Endings", "view_all", "off, on, unknown=Of unknown files, view_all=When all files are shown"),
        choice("show path in browser", "Show the Folder at the Top", "current directory", "off, current directory=Its name, "
               "full path=The whole path"),
        switch("follow playlist", "Go to the Song That Is Playing", False, "When the file browser opens"),
        Option("start directory", "Start Folder", FOLDER, "/", "Where the file browser begins"),
        choice("sort files", "Sort Files", "alpha", "alpha=By name, oldest=Oldest first, newest=Newest first, type=By type"),
        choice("sort dirs", "Sort Folders", "alpha", "alpha=By name, oldest=Oldest first, newest=Newest first"),
        choice("sort interpret number", "Numbers in Names", "numbers", "numbers=As numbers: 2 before 10, digits=Digit by digit: 10 before 2"),
        switch("sort case", "Capital Letters First", False, "When sorting", **A),
        choice("default codepage", "Text of Old Files", "utf-8", CODEPAGES, "For tags and playlists that aren’t Unicode", **A),
        number("max files in dir", "Most Files in a Folder", 5000, 1000, 100000, step=1000, **A),
        switch("dircache", "Keep the Folders in Memory", True, "Makes browsing faster", **A),
    )),
    ("Playlists", (
        choice("playlist viewer track display", "Songs in Playlists", "track name", "track name=File name, full path, "
               "title and album from tags=Title and album, title from tags=Title"),
        switch("playlist viewer icons", "Show Icons in Playlists", True),
        switch("playlist viewer indices", "Show Numbers in Playlists", True),
        switch("warn when erasing dynamic playlist", "Warn Before Losing a Changed Playlist", True),
        switch("keep current track when replacing playlist", "Keep the Current Song", True, "When another playlist is chosen"),
        choice("show queue options", "Offer to Queue Songs", "off", "off, on, in submenu", "Queued songs are played once", **A),
        switch("show shuffled adding options", "Offer to Add Shuffled", True, **A),
        choice("recursive directory insert", "Add Folders With Their Subfolders", "on", "on, off, ask", **A),
        number("max files in playlist", "Longest Playlist", 2000, 1000, 32000, "songs", step=1000, **A),
        Option("playlist catalog directory", "Playlist Folder", FOLDER, "/Playlists", "Also used by the Playlists tab", **A),
    )),
    ("Bookmarks", (
        choice("autocreate bookmarks", "Set a Bookmark When Stopping", "off", "off, on, ask, recent only - on=Only in the recent ones, "
               "recent only - ask=Ask\\, only in the recent ones"),
        choice("autoload bookmarks", "Load the Last Bookmark", "off", "off, on, ask"),
        choice("use most-recent-bookmarks", "List of Recent Bookmarks", "off", "off, on, unique only=One for each playlist, "
               "one per track=One for each song"),
        switch("autoupdate bookmarks", "Update the Bookmark When Stopping", False, **A),
    )),
)

SCREEN = (
    ("Light", (
        number("brightness", "Brightness", 16, 1, 32),
        choice("backlight timeout", "Light Stays On", "15", seconds("on=Always, off=Never on", 23)),
        choice("backlight timeout plugged", "Light Stays On While Charging", "15", seconds("on=Always, off=Never on", 23)),
        switch("caption backlight", "Light Up When the Song Changes", False),
        choice("backlight on button hold", "Light While Locked", "off", "normal=As usual, off, on"),
        choice("backlight fade in", "Fade In", "300", fade(7)),
        choice("backlight fade out", "Fade Out", "2000", fade(10)),
        choice("lcd sleep after backlight off", "Screen Sleeps After the Light", "5", seconds("off=Never, on=At once", 23),
               "Saves battery"),
    )),
    ("Buttons and Light", (
        switch("backlight filters first keypress", "First Press Only Turns On the Light", False),
        switch("No Backlight On Selected Actions", "Some Buttons Leave the Light Off", False, "While a song is playing"),
        Option("Selective Backlight Actions", "Buttons That Leave the Light Off", FLAGS, "0", "When some buttons leave the light off",
               [("1", "Volume"), ("2", "Play and pause"), ("4", "Winding"), ("8", "Skipping"), ("16", "Buttons without a use"),
                ("512", "Not while charging")]),
    )),
)

QUICK_NOTE = "Hold Menu on the iPod for the quick screen"
MENUS = (
    ("Start", (
        file("lang", "Language", "", "langs", ".lng"),
        choice("start in screen", "Start With", "root", "root=Main menu, previous=The last screen, wps=The song that was playing, "
               "files, db=Database, bookmarks=Recent bookmarks, menu=Settings, recording, radio, plugin=A plugin"),
        choice("default browser", "Select Shows", "files", "files, database, playlists", "The browser you get from the playing song"),
        Option("root menu order", "Main Menu", ORDER, "-", "What is in it, and in which order"),
    )),
    ("Quick Screen", (
        Option("qs top", "Top", QUICK, "-", QUICK_NOTE),
        Option("qs left", "Left", QUICK, "shuffle"),
        Option("qs right", "Right", QUICK, "repeat"),
        Option("qs bottom", "Bottom", QUICK, "-"),
        switch("shortcuts instead of quickscreen", "Shortcuts Instead of the Quick Screen", False),
    )),
    ("Holding Select", (
        choice("hotkey wps", "While Playing", "view playlist", "off, view playlist, show track info=Show song details, "
               "pitchscreen=Pitch screen, open with=Open with…, delete=Delete the song, bookmark=Set a bookmark, "
               "bookmark list=Show bookmarks, plugin=A plugin"),
        choice("hotkey tree", "In Lists of Files", "off", "off, properties, pictureflow=PictureFlow, open with=Open with…, delete, "
               "insert=Add to the playlist, insert shuffled=Add to the playlist\\, shuffled"),
    )),
    ("Sounds", (
        switch("hardware keyclick", "Click in the iPod", False),
        choice("keyclick", "Click in the Headphones", "off", STRENGTH),
        switch("keyclick repeats", "Click Again While Held", False),
    )),
    ("Lists and Scrolling", (
        switch("list wraparound", "Go On at the Other End of Lists", True),
        switch("scroll paginated", "Scroll Whole Pages", False),
        number("scroll speed", "Speed of Moving Text", 9, 0, 17),
        number("scroll delay", "Wait Before Text Moves", 1000, 0, 3000, "ms", step=100),
        number("bidir limit", "Move Text Back and Forth", 50, 0, 200, "%",
               "Text that is at most this much too long goes back and forth", step=25, **A),
        number("scroll step", "Step of Moving Text", 6, 1, 320, "pixels", **A),
        number("screen scroll step", "Step When Scrolling Sideways", 16, 1, 320, "pixels", **A),
        switch("Screen Scrolls Out Of View", "Icons Move Along Sideways", False, **A),
        switch("Disable main menu scrolling", "Text in the Main Menu Doesn’t Move", False, **A),
        choice("list order", "Order of Values", "ascending", "ascending=Small to large, descending=Large to small", **A),
        switch("hold_lr_for_scroll_in_list", "Scroll Sideways by Holding", True, "Hold left or right in a list", **A),
    )),
    ("Typing", (
        file("kbd", "On-Screen Keyboard", "-", "", ".kbd", **A),
        switch("morse input", "Type in Morse Code", False, **A),
    )),
)

POWER = (
    ("Switching Off", (
        number("idle poweroff", "Switch Off After", 10, 0, 60, "minutes", "When nothing is played. 0 is never"),
        number("sleeptimer duration", "Sleep Timer", 30, 5, 300, "minutes", step=5),
        switch("sleeptimer on startup", "Start the Sleep Timer at Startup", False),
        switch("keypress restarts sleeptimer", "Buttons Restart the Sleep Timer", False),
        switch("show shutdown message", "Show When It Switches Off", True, **A),
    )),
    ("Clock", (
        choice("time format", "Time", "24hour", "24hour=24 hours, 12hour=12 hours"),
        choice("alarm wakeup screen", "The Alarm Starts", "wps", "wps=The last song, fm=The radio, rec=A recording", **A),
    )),
    ("Computer and Accessories", (
        choice("usb charging", "Charge From USB", "on", "on, off, force=Even if the computer doesn’t offer it"),
        switch("usb hid", "Control the Computer", True, "The iPod’s buttons work as a keyboard while it is connected"),
        choice("usb keypad mode", "Buttons on the Computer", "multimedia", "multimedia=Music controls, presentation, browser, mouse"),
        switch("car adapter mode", "Car Mode", False, "Pauses and resumes with the car’s power"),
        switch("accessory power supply", "Power for Accessories", True),
        choice("serial bitrate", "Accessory Speed", "auto", "auto=Automatic, 9600, 19200, 38400, 57600", advanced=True,
               warning="With the wrong one, docks and remotes stop working"),
    )),
    ("Technical", (
        number("battery capacity", "Battery Capacity", 600, 300, 3000, "mAh", step=50, advanced=True,
               warning="Only change it for another battery, or the battery level is wrong"),
        number("disk spindown", "Disk Rests After", 5, 3, 254, "s", "Little use with a memory card", **A),
        number("glyphs", "Letters Kept Ready", 250, 50, 65540, note="More help with Chinese, Japanese and Korean, but take memory",
               step=10, **A),
        switch("clear settings on hold", "Reset With the Lock Switch", True,
               "Locked at startup, Rockbox starts without these settings. A way out when something is wrong", **A),
    )),
)

LOOK = (
    ("Text", (
        file("font", "Font", "15-Adobe-Helvetica", "fonts", ".fnt"),
    )),
    ("Colors", (
        Option("foreground color", "Text", COLOR, "cecfce"),
        Option("background color", "Background", COLOR, "000000"),
        choice("selector type", "Selected Line", "bar (gradient)", "pointer=Only a pointer, bar (inverse)=Inverted, bar (color)=One color, "
               "bar (gradient)=Two colors"),
        Option("line selector start color", "Selected Line, First Color", COLOR, "ffeb9c"),
        Option("line selector end color", "Selected Line, Second Color", COLOR, "b58e00"),
        Option("line selector text color", "Selected Line, Text", COLOR, "000000"),
        choice("list separator height", "Lines Between Entries", "off", "off, auto=Automatic"
               + "".join(f", {n}={n} pixel{'' if n == 1 else 's'}" for n in (1, 2, 3, 4, 5, 7, 9, 11, 13, 16, 20, 25, 30)), **A),
        Option("list separator color", "Color of Those Lines", COLOR, "808080", **A),
    )),
    ("Bars and Icons", (
        choice("statusbar", "Status Bar", "top", "off, top, bottom"),
        choice("volume display", "Volume", "graphic", "graphic=As a picture, numeric=As a number"),
        choice("battery display", "Battery", "graphic", "graphic=As a picture, numeric=As a number"),
        choice("scrollbar", "Scroll Bar", "left", "off, left, right"),
        number("scrollbar width", "Scroll Bar Width", 6, 3, 32, "pixels"),
        switch("show icons", "Icons in Menus", True),
        file("iconset", "Icons", "tango_icons.16x16", "icons", ".bmp"),
        file("viewers iconset", "Icons of Files", "tango_icons_viewers.16x16", "icons", ".bmp"),
    )),
    ("Parts of the Theme", (
        file("wps", "Playing Screen", "cabbiev2", "wps", ".wps"),
        file("sbs", "Menu Screen", "-", "wps", ".sbs"),
        file("fms", "Radio Screen", "cabbiev2", "wps", ".fms", **A),
        file("backdrop", "Background Picture", "/.rockbox/backdrops/cabbiev2.bmp", "backdrops", ".bmp"),
        file("filetype colours", "Colors of Files", "-", "themes", ".colours", **A),
        Option("ui viewport", "Menu Area", FILE, "-", "Numbers in Rockbox’s viewport format", **A),
    )),
)


@dataclass
class Page:
    id: str
    title: str
    icon: str
    about: str
    groups: tuple

    @property
    def options(self):
        return [option for _title, options in self.groups for option in options]


PAGES = (
    Page("sound", "Sound", "audio-speakers-symbolic", "Volume limit, stereo, ReplayGain, effects", SOUND),
    Page("equalizer", "Equalizer", "preferences-other-symbolic", "Ten bands, with presets", EQUALIZER),
    Page("playback", "Playback", "media-playback-start-symbolic", "Shuffle, repeat, crossfade, resuming", PLAYBACK),
    Page("library", "Library and Files", "folder-music-symbolic", "Database, sorting, playlists, bookmarks", LIBRARY),
    Page("screen", "Screen and Light", "display-brightness-symbolic", "Brightness, backlight, sleep", SCREEN),
    Page("menus", "Menus and Buttons", "input-keyboard-symbolic", "Language, main menu, quick screen, clicks", MENUS),
    Page("power", "Power and System", "battery-symbolic", "Switching off, sleep timer, USB, accessories", POWER),
)
LOOK_PAGE = Page("look", "Look", "applications-graphics-symbolic", "Font, colors, bars and icons", LOOK)
OPTIONS = {option.key.lower(): option for page in (*PAGES, LOOK_PAGE) for option in page.options}

# what the main menu can show, in Rockbox's own order. "settings" is always in it
MAIN_MENU = (("bookmarks", "Recent Bookmarks"), ("files", "Files"), ("database", "Database"), ("wps", "Now Playing / Resume"),
             ("settings", "Settings"), ("recording", "Recording"), ("radio", "FM Radio"), ("playlists", "Playlists"),
             ("plugins", "Plugins"), ("system_menu", "System"), ("shortcuts", "Shortcuts"))
# settings Rockbox doesn't allow on the quick screen
NOT_QUICK = {"volume limit", "max files in playlist", "max files in dir", "no backlight on selected actions",
             "selective backlight actions", "dircache", "tagcache_ram", "tagcache_autoupdate", "cuesheet support", "root menu order"}


def quick_choices():
    """What can be on the quick screen: (name in config.cfg, title)"""
    return [("-", "Nothing"), *sorted(((o.key, o.title) for o in OPTIONS.values() if o.kind in (SWITCH, CHOICE, NUMBER)
                                       and o.key.lower() not in NOT_QUICK), key=lambda pair: pair[1].casefold())]


def main_menu(value):
    """[(name, whether it is shown)] in the order of the menu"""
    names = [name for name, _ in MAIN_MENU]
    if value.strip() in ("", "-"):
        return [(name, True) for name in names]
    shown = []
    for part in value.split(","):
        name = part.strip().split(" ")[0]
        if name in names and name not in shown:
            shown.append(name)
    if "settings" not in shown:
        shown.append("settings")
    return [(name, True) for name in shown] + [(name, False) for name in names if name not in shown]


def write_main_menu(entries):
    shown = [name for name, on in entries if on or name == "settings"]
    return "-" if shown == [name for name, _ in MAIN_MENU] else ", ".join(shown)


def read(settings):
    """key in lowercase -> value of every option. settings: from config.cfg, with names in lowercase"""
    return {key: option.clean(settings[key]) if key in settings else option.default for key, option in OPTIONS.items()}


def fits(key, value):
    return len(f"{key}: {value}".encode()) <= LONGEST_LINE
