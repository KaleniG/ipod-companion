import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ipod_companion import equalizer, options, rockbox, shortcuts, themes  # noqa: E402
from ipod_companion.options import OPTIONS  # noqa: E402
from ipod_companion.shortcuts import Shortcut  # noqa: E402
from test_reading import read, write  # noqa: E402

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rockbox-4.0.json"), encoding="utf-8") as f:
    FACTS = json.load(f)        # from Rockbox's source, see options.py


class Options(unittest.TestCase):
    def test_as_in_rockbox(self):
        self.assertEqual({o.key for o in OPTIONS.values()} ^ set(FACTS), {"usb mode"})
        for option in OPTIONS.values():
            fact = FACTS[option.key]
            with self.subTest(option.key):
                if option.kind in ("switch", "choice"):
                    self.assertEqual({v for v, _ in option.values}, set(fact["values"]))
                    self.assertEqual(len(option.values), len(fact["values"]))
                if option.kind == "number":
                    self.assertEqual((option.low, option.high, option.step), (fact["low"], fact["high"], fact["step"]))
                if fact["kind"] != "custom":
                    self.assertEqual(option.default, fact["default"])
                self.assertEqual(option.clean(option.default), option.default)
                self.assertTrue(option.title and options.fits(option.key, option.default))
        quick = {key for key, _ in options.quick_choices()}
        self.assertFalse(quick & {key for key, fact in FACTS.items() if fact["banned"]})

    def test_labels(self):
        for option in OPTIONS.values():
            for written, label in option.values:
                self.assertTrue(label and "\\" not in label and "=" not in label, (option.key, written, label))
            self.assertFalse(re.search(r"\\\\|\.$", option.note + option.title), option.key)
        self.assertEqual(OPTIONS["replaygain preamp"].show("-35"), "-3.5 dB")
        self.assertEqual(OPTIONS["skip length"].show("90"), "1.5 minutes")
        self.assertEqual(OPTIONS["channels"].show("karaoke"), "Karaoke, without most voices")
        self.assertEqual(OPTIONS["font"].show("/.rockbox/fonts/22-ProFontIIx.fnt"), "22-ProFontIIx")

    def test_reading(self):
        values = options.read(themes.parse("Volume Limit: 99\r\nrepeat: ALL\r\nshuffle: maybe\r\nscroll speed: x\r\n"
                                           "foreground color: EFCF00\r\neq peak filter 1: 70,12,-35\r\nqs top: volume limit\r\n"
                                           "disable main menu scrolling: on\r\nunknown thing: 5\r\n"))
        self.assertEqual((values["volume limit"], values["repeat"], values["shuffle"], values["scroll speed"]), ("6", "all", "off", "9"))
        self.assertEqual((values["foreground color"], values["eq peak filter 1"]), ("efcf00", "70, 12, -35"))
        self.assertEqual((values["disable main menu scrolling"], values["bass"]), ("on", "0"))
        self.assertEqual(set(values), set(OPTIONS))

    def test_main_menu(self):
        names = [name for name, _ in options.MAIN_MENU]
        for default in ("-", "", ", ".join(names) + ", "):
            self.assertEqual(options.main_menu(default), [(n, True) for n in names])
        entries = options.main_menu("wps, files, nonsense, wps, ")
        self.assertEqual(entries[:4], [("wps", True), ("files", True), ("settings", True), ("bookmarks", False)])
        self.assertEqual(options.write_main_menu(entries), "wps, files, settings")
        self.assertEqual(OPTIONS["root menu order"].clean("wps, files, settings, "), "wps, files, settings")
        self.assertEqual(options.write_main_menu([(n, True) for n in names]), "-")

    def test_equalizer(self):
        flat = equalizer.built_in("Flat")
        self.assertEqual({k: OPTIONS[k].default for k in equalizer.KEYS}, flat)
        self.assertEqual(equalizer.curve([flat[b] for b in options.BANDS], [100, 1000]), [0, 0])
        bands = [flat[b] for b in options.BANDS]
        bands[5] = "1000, 10, 60"
        near = equalizer.curve(bands, [20, 1000, 20000])
        self.assertAlmostEqual(near[1], 6, 2)
        self.assertLess(max(near[0], near[2]), 0.1)
        bands = [*bands[:5], "1000, 10, 0", *bands[6:]]
        bands[0], bands[9] = "100, 7, 60", "8000, 7, -90"
        ends = equalizer.curve(bands, [5, 900, 22000])
        self.assertAlmostEqual(ends[0], 6, 1)
        self.assertAlmostEqual(ends[1], 0, 0)
        self.assertAlmostEqual(ends[2], -9, 1)
        for name in equalizer.BUILT_IN:
            settings = equalizer.built_in(name)
            for key, value in settings.items():
                self.assertEqual(OPTIONS[key].clean(value), value)
            # the precut leaves room for the loudest band
            self.assertEqual(int(settings["eq precut"]), max(0, *(equalizer.band(settings[b])[2] for b in options.BANDS)))


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name

    def test_changing(self):
        write(self.root, ".rockbox/config.cfg", "# comment: x\r\nvolume: -34\r\nScreen Scrolls Out Of View: on\r\nrepeat: one\r\n")
        themes.change_settings(self.root, {"Screen Scrolls Out Of View": "off", "Semitone pitch change": "on"}, ["repeat"], False)
        self.assertEqual(read(os.path.join(self.root, ".rockbox/config.cfg")).decode(),
                         "# comment: x\r\nvolume: -34\r\nScreen Scrolls Out Of View: off\r\nSemitone pitch change: on\r\n")

    def test_presets(self):
        self.assertEqual(equalizer.saved(self.root), {})
        rock = equalizer.built_in("Rock")
        equalizer.save(self.root, "Mine", rock)
        write(self.root, ".rockbox/eqs/part.cfg", "eq peak filter 3: 300, 10, 20\n")
        write(self.root, ".rockbox/eqs/other.cfg", "volume: 3\n")
        found = equalizer.saved(self.root)
        self.assertEqual((set(found), found["Mine"]), ({"Mine", "part"}, rock))
        self.assertEqual((found["part"]["eq peak filter 3"], found["part"]["eq enabled"]), ("300, 10, 20", "off"))
        equalizer.delete(self.root, "Mine")
        self.assertEqual(set(equalizer.saved(self.root)), {"part"})

    def test_shortcuts(self):
        self.assertEqual(shortcuts.read(self.root), [])
        write(self.root, shortcuts.FILE, "junk\n[Shortcut]\n  type: browse\ndata: /Music/A: B/\n# x: y\nname: AB\n\n[shortcut]\nname: no type\n"
              "[shortcut]\ntype: apply\ndata: repeat: one\nicon: 5\n[shortcut]\ntype: debug\ndata: x")
        found = shortcuts.read(self.root)
        self.assertEqual(found, [Shortcut("browse", "/Music/A: B/", "AB"), Shortcut("apply", "repeat: one", icon="5"),
                                 Shortcut("debug", "x")])
        found.append(Shortcut("time", "sleep 20"))
        shortcuts.write(self.root, found)
        self.assertEqual(shortcuts.read(self.root), found)
        self.assertEqual([s.title() for s in found], ["AB", "repeat: one", "x", "Sleep in 20 minutes"])

    def test_name(self):
        for text, wanted in (("Rockbox!", ""), ("", ""), ("  My   iPod \n", "My iPod")):
            write(self.root, rockbox.NAME, text)
            self.assertEqual(rockbox.ipod_name(self.root), wanted)


if __name__ == "__main__":
    unittest.main()
