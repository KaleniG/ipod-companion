import os
import random
import struct
import sys
import tarfile
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ipod_companion import device, models, preview, rockbox, storage, themes  # noqa: E402

MAGIC = 0x54434810


def write(root, path, data=b"x"):
    path = os.path.join(root, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())


def make_database(root, songs):
    """songs: (artist, album, title, path, milliseconds)"""
    texts = {tag: bytearray(struct.pack("<Iii", MAGIC, 0, 0)) for tag in (0, 1, 3, 4, 7, 12)}

    def add(tag, text):
        seek = len(texts[tag])
        raw = text.encode() + b"\0"
        texts[tag] += struct.pack("<ii", len(raw), 0) + raw
        return seek

    seen, rows = {}, []
    for artist, album, title, path, length in songs:
        row = [0] * 24
        for tag, text in ((0, artist), (1, album), (3, title), (4, path), (7, artist), (12, artist)):
            row[tag] = seen.setdefault((tag, text), None) or seen.__setitem__((tag, text), add(tag, text)) or seen[tag, text]
        row[14] = length
        rows.append(row)
    rows.append([12] * 23 + [1])  # a deleted entry
    for tag, data in texts.items():
        write(root, f".rockbox/database_{tag}.tcd", bytes(data))
    write(root, ".rockbox/database_idx.tcd",
          struct.pack("<Iiiiii", MAGIC, 0, len(rows), 0, 1, 0) + b"".join(struct.pack("<24i", *r) for r in rows))


class Rockbox(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name
        self.addCleanup(self.dir.cleanup)

    def test_info(self):
        self.assertIsNone(rockbox.info(self.root))
        write(self.root, ".rockbox/rockbox-info.txt",
              "Target: ipodvideo\nMemory: 64\nVersion: 4.0\nFeatures: albumart:rtc\n")
        write(self.root, ".rockbox/config.cfg", "# comment\nwps: /.rockbox/wps/My_Theme.wps\n")
        info = rockbox.info(self.root)
        self.assertEqual((info.version, info.target, info.memory_mb, info.theme), ("4.0", "ipodvideo", 64, "My Theme"))
        self.assertEqual(models.feature_names(info.features), ["Album Art", "Clock"])

    def test_library(self):
        self.assertIsNone(rockbox.library(self.root))
        make_database(self.root, [("A", "One", "a", "/1", 60000), ("A", "One", "b", "/2", 60000), ("B", "One", "c", "/3", 1500)])
        library = rockbox.library(self.root)
        self.assertEqual((library.songs, library.albums, library.artists, library.seconds), (3, 2, 2, 121))
        self.assertEqual(library.top_artists, [("A", 2), ("B", 1)])

    def test_library_of_an_unknown_version(self):
        write(self.root, ".rockbox/database_idx.tcd", struct.pack("<Iiiiii", 1, 0, 1, 0, 0, 0))
        self.assertIsNone(rockbox.library(self.root))
        write(self.root, ".rockbox/database_idx.tcd", b"cut")
        self.assertIsNone(rockbox.library(self.root))

    def resume(self, index, path):
        write(self.root, ".rockbox/.resume.cfg", f"IDX: {index}\nCRC: {rockbox._checksum(path)}\n")

    def test_last_song(self):
        # the second song was inserted before the first
        write(self.root, ".rockbox/.playlist_control",
              "P:6::\nA:0:-1:/<HDD0>/Music/B - b.flac\nA:0:-1:/<HDD0>/Music/A - a.flac\nF:1:0\n")
        self.assertIsNone(rockbox.last_song(self.root))
        self.resume(1, "/Music/B - b.flac")
        self.assertEqual(rockbox.last_song(self.root), ("b", "B"))  # from the file name
        make_database(self.root, [("Band", "One", "Song", "/<HDD0>/Music/B - b.flac", 1000)])
        self.assertEqual(rockbox.last_song(self.root), ("Song", "Band"))
        self.resume(1, "/Music/something else.flac")
        self.assertIsNone(rockbox.last_song(self.root))
        self.resume(-1, "")
        self.assertIsNone(rockbox.last_song(self.root))

    def test_checksum(self):
        # CRC-32/MPEG-2 of "123456789"
        self.assertEqual(rockbox._checksum("123456789"), 0x0376E6E7)

    def test_damaged_files(self):
        """Whatever is in the files, reading them gives an answer or None, never an error."""
        make_database(self.root, [("A", "One", "a", "/<HDD0>/Music/a.flac", 60000), ("B", "Two", "b", "/2", 1000)])
        write(self.root, ".rockbox/.playlist_control", "P:6::\nA:0:-1:/<HDD0>/Music/a.flac\nF:1:0\n")
        self.resume(0, "/Music/a.flac")
        write(self.root, ".rockbox/rockbox-info.txt", "Version: 4.0\nMemory: lots\nFeatures:\n")
        name = "x".encode("utf-16-le")
        write(self.root, "iPod_Control/iTunes/iTunesDB", b"mhypmhod" + struct.pack("<IIII", 24, 0, 1, 0) + bytes(8)
              + struct.pack("<III", len(name), 1, 0) + name)
        self.assertEqual(rockbox.last_song(self.root), ("a", "A"))
        files = [os.path.join(folder, f) for folder, _, fs in os.walk(self.root) for f in fs]
        rng = random.Random(1)
        for _ in range(3000):
            path = rng.choice(files)
            with open(path, "rb") as f:
                good = f.read()
            bad = bytearray(good)
            for _ in range(rng.randint(1, 6)):
                if bad:
                    bad[rng.randrange(len(bad))] = rng.choice((0, 0x7F, 0xFF, 0x3A, rng.randrange(256)))
            write(self.root, path, bytes(bad[:rng.randint(0, len(bad))] if rng.random() < 0.4 else bad))
            for read in (rockbox.info, rockbox.library, rockbox.last_song, rockbox.ipod_name):
                read(self.root)
            write(self.root, path, good)

    def test_name(self):
        self.assertEqual(rockbox.ipod_name(self.root), "")
        name = "Doctor’s iPod".encode("utf-16-le")
        entry = b"mhod" + struct.pack("<IIII", 24, 0, 1, 0) + bytes(8) + struct.pack("<III", len(name), 1, 0) + name
        write(self.root, "iPod_Control/iTunes/iTunesDB", b"mhbd" + bytes(40) + b"mhyp" + bytes(20) + entry)
        self.assertEqual(rockbox.ipod_name(self.root), "Doctor’s iPod")
        write(self.root, "iPod_Control/iTunes/iTunesDB", b"mhbd" + b"mhyp" + b"mhod")
        self.assertEqual(rockbox.ipod_name(self.root), "")


class Storage(unittest.TestCase):
    def test_kinds(self):
        for path, beside_music, kind in (
            ("Music/A/B/song.flac", True, storage.MUSIC),
            ("Music/A/B/cover.jpg", True, storage.ART),
            ("Music/A/folder.jpg", False, storage.ART),
            ("iPod_Control/Music/F00/ABCD.m4a", True, storage.MUSIC),
            ("iPod_Control/iTunes/iTunesDB", False, storage.SYSTEM),
            ("Photos/Thumbs/F1023_1.ithmb", False, storage.MEDIA),
            ("Photos/Photo Database", False, storage.MEDIA),
            ("film.mp4", False, storage.MEDIA),
            (".rockbox/wps/cabbie/battery.bmp", False, storage.THEMES),
            (".rockbox/rockbox.ipod", False, storage.SYSTEM),
            ("Playlists/mix.m3u8", False, storage.MUSIC),
            ("Notes/hello.txt", False, storage.OTHER),
        ):
            *folders, name = path.split("/")
            extension = os.path.splitext(name)[1][1:].lower()
            self.assertEqual(storage.kind_of([f.lower() for f in folders], extension, beside_music), kind, path)

    def test_measure(self):
        with tempfile.TemporaryDirectory() as root:
            write(root, "Music/a.flac", bytes(9000))
            write(root, "Music/b.m4a", bytes(5000))
            write(root, "Music/cover.jpg", bytes(3000))
            write(root, "Notes/n.txt")
            usage = storage.measure(root)
            self.assertEqual((usage.files[storage.MUSIC], usage.files[storage.ART], usage.files[storage.OTHER]), (2, 1, 1))
            self.assertEqual([(name, songs) for name, songs, _ in usage.formats], [("FLAC", 1), ("M4A", 1)])
            self.assertGreaterEqual(usage.sizes[storage.MUSIC], 14000)
            self.assertIsNone(storage.measure(root, lambda: True))


class Device(unittest.TestCase):
    """A made-up /sys with an iPod (sdb) next to another disk (sda)."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        root = self.dir.name
        for usb, disk, vendor, product, maker in (("1-1", "sda", "0781", "5567", "SanDisk"),
                                                  ("1-2", "sdb", "05ac", "1209", "Rockbox.org")):
            top = f"devices/usb1/{usb}"
            for name, value in (("idVendor", vendor), ("idProduct", product), ("manufacturer", maker),
                                ("serial", "0001"), ("speed", "480")):
                write(root, f"{top}/{name}", value + "\n")
            base = f"{top}/{usb}:1.0/block/{disk}"
            write(root, f"{base}/size", "1000\n")
            write(root, f"{base}/device/vendor", "iFlash-P\n")
            write(root, f"{base}/device/model", "latform iPod Ada\n")
            write(root, f"{base}/queue/logical_block_size", "2048\n")
            write(root, f"{base}/queue/max_sectors_kb", "120\n")
            for n, size in ((1, "100"), (2, "900")):
                write(root, f"{base}/{disk}{n}/partition", f"{n}\n")
                write(root, f"{base}/{disk}{n}/size", size + "\n")
                write(root, f"{base}/{disk}{n}/dev", f"250:{n}\n")
                os.makedirs(f"{root}/class", exist_ok=True)
                os.symlink(f"{root}/{base}/{disk}{n}", f"{root}/class/{disk}{n}")
            os.symlink(f"{root}/{base}", f"{root}/class/{disk}")
            os.makedirs(f"{root}/bus", exist_ok=True)
            os.symlink(f"{root}/{top}", f"{root}/bus/{usb}")
        old = device.SYS_BLOCK, device.SYS_USB
        self.addCleanup(lambda: (setattr(device, "SYS_BLOCK", old[0]), setattr(device, "SYS_USB", old[1])))
        device.SYS_BLOCK, device.SYS_USB = f"{root}/class", f"{root}/bus"

    def test_find(self):
        found = device.find()
        self.assertEqual((found.partition, found.root), ("/dev/sdb2", ""))
        usb = found.usb
        self.assertEqual((usb.disk, usb.disk_model, usb.disk_size), ("sdb", "iFlash-Platform iPod Ada", 512000))
        self.assertTrue(usb.rockbox_mode and usb.may_stall)
        self.assertIsNone(device.usb_device("sda1"))
        self.assertTrue(device.is_plugged_in())

    def test_unplugged(self):
        os.unlink(f"{device.SYS_USB}/1-2")
        for name in ("sdb", "sdb1", "sdb2"):
            os.unlink(f"{device.SYS_BLOCK}/{name}")
        self.assertIsNone(device.find())
        self.assertFalse(device.is_plugged_in())

    def test_models(self):
        self.assertEqual(models.identify("ipodvideo", 64, 2048).generation, "5.5 generation")
        self.assertEqual(models.identify("ipodvideo", 32, 512).generation, "5th generation")
        self.assertEqual(models.identify("").name, "iPod")


def make_theme(root, name, font="12-Test.fnt", skins=("wps", "sbs"), extra="", folder=".rockbox"):
    """A theme with a picture for each skin's folder."""
    lines = [f"{skin}: /.rockbox/wps/{name}.{skin}" for skin in skins]
    write(root, f"{folder}/themes/{name}.cfg", "# a theme\r\n" + "\r\n".join(
        [*lines, f"font: /.rockbox/fonts/{font}", "iconset: /.rockbox/icons/shared.bmp", extra]) + "\r\n")
    for skin in skins:
        write(root, f"{folder}/wps/{name}.{skin}", f"%xl(a,a.bmp)\n%Fl(2,14-{name}.fnt)\n{skin} of {name}")
    write(root, f"{folder}/wps/{name}/a.bmp", b"picture of " + name.encode())
    write(root, f"{folder}/fonts/{font}", b"font")
    write(root, f"{folder}/fonts/14-{name}.fnt", b"font of " + name.encode())
    write(root, f"{folder}/icons/shared.bmp", b"icons")


def read(path):
    with open(path, "rb") as f:
        return f.read()


def listing(root):
    return {os.path.relpath(os.path.join(folder, f), root): read(os.path.join(folder, f))
            for folder, _, names in os.walk(root) for f in names}


class Themes(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.ipod, self.work = os.path.join(self.dir.name, "ipod"), os.path.join(self.dir.name, "work")
        os.makedirs(self.work)
        make_theme(self.ipod, "Blue")
        make_theme(self.ipod, "Red")
        write(self.ipod, ".rockbox/config.cfg",
              "# .cfg file created by rockbox 4.0\r\n\r\nvolume: -34\r\nwps: /.rockbox/wps/Blue.wps\r\n"
              "sbs: /.rockbox/wps/Blue.sbs\r\nfms: /.rockbox/wps/Old.fms\r\nui viewport: 1,2,3,4,-,-,-\r\nshuffle: on\r\n")
        write(self.ipod, ".rockbox/rockbox.ipod", b"program")
        write(self.ipod, "Music/song.flac", b"music")

    def zip(self, source, name="t.zip", prefix=""):
        path = os.path.join(self.dir.name, name)
        with zipfile.ZipFile(path, "w") as z:
            for file, data in listing(source).items():
                z.writestr(prefix + file, data)
        return path

    def add(self, source, screen=(320, 240)):
        package = themes.open_package(source, screen)
        themes.install(themes.collect(self.ipod), package)
        return package.themes

    def test_collect(self):
        collection = themes.collect(self.ipod)
        self.assertEqual([(t.name, t.current, t.missing) for t in collection.themes],
                         [("Blue", True, []), ("Red", False, [])])
        self.assertEqual(collection.theme("red").files, {
            "themes/red.cfg", "wps/red.wps", "wps/red.sbs", "wps/red/a.bmp", "fonts/12-test.fnt", "fonts/14-red.fnt",
            "icons/shared.bmp"})
        self.assertEqual(collection.unused, {})
        os.unlink(f"{self.ipod}/.rockbox/fonts/14-Red.fnt")
        self.assertEqual(themes.collect(self.ipod).theme("Red").missing, ["14-Red.fnt"])

    def test_remove(self):
        before = listing(self.ipod)
        collection = themes.collect(self.ipod)
        with self.assertRaises(themes.ThemeError):
            themes.remove(collection, collection.theme("Blue"))
        self.assertEqual(listing(self.ipod), before)
        copy = os.path.join(self.dir.name, "copies", "Red.zip")
        themes.remove(collection, collection.theme("Red"), copy)
        gone = set(before) - set(listing(self.ipod))
        self.assertEqual(gone, {".rockbox/themes/Red.cfg", ".rockbox/wps/Red.wps", ".rockbox/wps/Red.sbs",
                                ".rockbox/wps/Red/a.bmp", ".rockbox/fonts/14-Red.fnt"})
        self.assertFalse(os.path.exists(f"{self.ipod}/.rockbox/wps/Red"))
        self.assertEqual(self.add(copy), ["Red"])  # undo
        self.assertEqual(listing(self.ipod), before)

    def test_clean_up(self):
        make_theme(self.ipod, "Gone", font="99-Gone.fnt")
        os.unlink(f"{self.ipod}/.rockbox/themes/Gone.cfg")
        write(self.ipod, ".rockbox/wps/cabbiev2/battery.bmp", b"stock")
        write(self.ipod, ".rockbox/fonts/08-Rockfont.fnt", b"stock")
        write(self.ipod, ".rockbox/fonts/14-Pack.fnt", b"pack")
        write(self.ipod, ".rockbox/rocks/viewers/rockbox-fonts.config", "font: 14-Pack\n")
        write(self.ipod, ".rockbox/fonts/14-Blue.gc", b"cache")
        write(self.ipod, ".rockbox/fonts/14-Gone.gc", b"cache")
        before = listing(self.ipod)
        collection = themes.collect(self.ipod)
        self.assertEqual(collection.unused, {
            "wps": {"wps/gone.wps", "wps/gone.sbs", "wps/gone/a.bmp"},
            "fonts": {"fonts/99-gone.fnt", "fonts/14-gone.fnt", "fonts/14-gone.gc"}})
        copy = os.path.join(self.dir.name, "unused.zip")
        size = themes.clean_up(collection, ["wps"], copy)
        self.assertEqual(size, sum(len(before[f".rockbox/wps/{f}"]) for f in ("Gone.wps", "Gone.sbs", "Gone/a.bmp")))
        after = listing(self.ipod)
        self.assertEqual(set(before) - set(after), {".rockbox/wps/Gone.wps", ".rockbox/wps/Gone.sbs", ".rockbox/wps/Gone/a.bmp"})
        with zipfile.ZipFile(copy) as z:
            self.assertEqual(set(z.namelist()), set(before) - set(after))
        # and back again, although there is no theme in it
        self.assertEqual(self.add(copy), [])
        self.assertEqual(listing(self.ipod), before)
        themes.clean_up(themes.collect(self.ipod), ["wps"])
        self.assertEqual(listing(self.ipod), after)
        # everything the themes use is still there
        self.assertEqual([t.missing for t in themes.collect(self.ipod).themes], [[], []])

    def test_choose(self):
        os.utime(f"{self.ipod}/.rockbox/rockbox.ipod", (1000, 1000))
        collection = themes.collect(self.ipod)
        themes.choose(collection, collection.theme("Red"), running=False)
        config = themes.parse(read(f"{self.ipod}/.rockbox/config.cfg").decode())
        self.assertEqual(config, {
            "volume": "-34", "shuffle": "on", "wps": "/.rockbox/wps/Red.wps", "sbs": "/.rockbox/wps/Red.sbs",
            "font": "/.rockbox/fonts/12-Test.fnt", "iconset": "/.rockbox/icons/shared.bmp"})
        self.assertTrue(themes.collect(self.ipod).theme("Red").current)
        self.assertIn("Blue.wps", read(f"{self.ipod}/.rockbox/config.cfg.old").decode())
        self.assertEqual(os.path.getmtime(f"{self.ipod}/.rockbox/rockbox.ipod"), 1000)
        themes.choose(collection, collection.theme("Blue"), running=True)
        self.assertGreater(os.path.getmtime(f"{self.ipod}/.rockbox/rockbox.ipod"), 1000)  # Rockbox offers to restart
        self.assertEqual(read(f"{self.ipod}/.rockbox/rockbox.ipod"), b"program")

    def test_choose_with_settings_waiting_for_a_restart(self):
        """Rockbox saves settings as config.cfg.new, which wins when it starts."""
        write(self.ipod, ".rockbox/config.cfg.new", "volume: -20\r\nwps: /.rockbox/wps/Blue.wps\r\n")
        collection = themes.collect(self.ipod)
        themes.choose(collection, collection.theme("Red"), running=True)
        self.assertFalse(os.path.exists(f"{self.ipod}/.rockbox/config.cfg.new"))
        config = themes.parse(read(f"{self.ipod}/.rockbox/config.cfg").decode())
        self.assertEqual((config["volume"], config["wps"]), ("-20", "/.rockbox/wps/Red.wps"))

    def test_add(self):
        make_theme(self.work, "Green")
        write(self.work, ".rockbox/rockbox.ipod", b"evil")
        write(self.work, ".rockbox/config.cfg", "volume: 6")
        write(self.work, ".rockbox/rocks/apps/evil.rock", b"evil")
        write(self.work, ".rockbox/wps/Green/notes.txt", b"notes")
        write(self.work, "__MACOSX/.rockbox/wps/._Green.wps", b"junk")
        write(self.work, ".rockbox/themes/._Green.cfg", b"junk")
        before = listing(self.ipod)
        new = {".rockbox/themes/Green.cfg", ".rockbox/wps/Green.wps", ".rockbox/wps/Green.sbs", ".rockbox/wps/Green/a.bmp",
               ".rockbox/fonts/14-Green.fnt"}
        for source in (self.zip(self.work), self.zip(self.work, prefix="theme-main/"), self.work):
            self.assertEqual(self.add(source), ["Green"])
            after = listing(self.ipod)
            self.assertEqual(set(after) - set(before), new)
            self.assertEqual({f: after[f] for f in before}, before)
            collection = themes.collect(self.ipod)
            self.assertEqual(collection.theme("Green").missing, [])
            themes.remove(collection, collection.theme("Green"))
            self.assertEqual(listing(self.ipod), before)

    def test_add_without_a_rockbox_folder(self):
        make_theme(self.work, "Green", folder="Green theme")
        self.assertEqual(self.add(self.zip(self.work)), ["Green"])
        self.assertEqual(themes.collect(self.ipod).theme("Green").missing, [])

    def test_add_a_zip_in_a_zip(self):
        make_theme(self.work, "Green")
        inner = self.zip(self.work, "inner.zip")
        outer = os.path.join(self.dir.name, "outer.zip")
        with zipfile.ZipFile(outer, "w") as z:
            z.write(inner, "Green-main/.rockbox.zip")
            z.writestr("Green-main/readme.md", "hi")
        self.assertEqual(self.add(outer), ["Green"])
        self.assertEqual(themes.collect(self.ipod).theme("Green").missing, [])

    def test_add_skins_without_a_cfg(self):
        write(self.work, "Green-main/wps/Green.wps", "%xl(a,a.bmp)")
        write(self.work, "Green-main/wps/Green/a.bmp", "x")
        self.assertEqual(self.add(self.zip(self.work)), ["Green"])
        theme = themes.collect(self.ipod).theme("Green")
        self.assertEqual((theme.settings, theme.missing), ({"wps": "/.rockbox/wps/Green.wps"}, []))

    def test_add_the_version_for_this_screen(self):
        for size in ("176x132", "320x240"):
            make_theme(self.work, "Green", folder=f"Green/{size}/.rockbox", extra=f"# {size}")
        self.add(self.zip(self.work))
        self.assertIn("320x240", read(f"{self.ipod}/.rockbox/themes/Green.cfg").decode())
        with self.assertRaisesRegex(themes.ThemeError, "another screen size"):
            self.add(self.zip(self.work), (220, 176))

    def test_add_keeps_what_others_use(self):
        make_theme(self.work, "Green")
        write(self.work, ".rockbox/fonts/12-Test.fnt", b"another font")
        write(self.work, ".rockbox/icons/shared.bmp", b"other icons")
        self.add(self.work)
        after = listing(self.ipod)
        self.assertEqual((after[".rockbox/fonts/12-Test.fnt"], after[".rockbox/icons/shared.bmp"]), (b"font", b"icons"))

    def test_update(self):
        make_theme(self.work, "Red")
        write(self.work, ".rockbox/wps/Red/a.bmp", b"a new picture")
        self.add(self.work)
        self.assertEqual(listing(self.ipod)[".rockbox/wps/Red/a.bmp"], b"a new picture")

    def test_refused(self):
        def archive(entries):
            path = os.path.join(self.dir.name, f"bad{len(os.listdir(self.dir.name))}.zip")
            with zipfile.ZipFile(path, "w") as z:
                for file, data in entries.items():
                    z.writestr(file, data)
            return path
        cfg = ".rockbox/themes/T.cfg"
        write(self.dir.name, "text.zip", b"this isn't a zip file")
        cut = self.zip(self.ipod, "whole.zip")
        write(self.dir.name, "cut.zip", read(cut)[:-60])
        before = listing(self.dir.name)
        for source, why in (
            (archive({"readme.txt": "hi"}), "no Rockbox theme"),
            (archive({}), "no Rockbox theme"),
            (archive({".rockbox/wps/T/a.bmp": "x"}), "no Rockbox theme"),
            (archive({"inner.zip": "x"}), "no Rockbox theme"),
            (archive({"../../.rockbox/themes/T.cfg": "x", "../.rockbox/wps/T.wps": "x"}), "no Rockbox theme"),
            (archive({cfg: "x", ".rockbox/wps/T/a:b.bmp": "x"}), "can’t store"),
            (os.path.join(self.dir.name, "text.zip"), "zip file or a folder"),
            (os.path.join(self.dir.name, "cut.zip"), "zip file or a folder|damaged"),
            (os.path.join(self.dir.name, "nothing.zip"), "zip file or a folder"),
        ):
            with self.assertRaisesRegex(themes.ThemeError, why, msg=source):
                self.add(source)
        after = listing(self.dir.name)
        self.assertEqual({f: after[f] for f in before if f.startswith("ipod/")},
                         {f: d for f, d in after.items() if f.startswith("ipod/")})

    def test_too_large(self):
        make_theme(self.work, "Green")
        old, themes.MAX_BYTES = themes.MAX_BYTES, 20
        self.addCleanup(setattr, themes, "MAX_BYTES", old)
        with self.assertRaisesRegex(themes.ThemeError, "too large"):
            self.add(self.work)

    def test_tar(self):
        make_theme(self.work, "Green")
        path = os.path.join(self.dir.name, "t.tar.gz")
        with tarfile.open(path, "w:gz") as t:
            t.add(os.path.join(self.work, ".rockbox"), "Green/.rockbox")
        self.assertEqual(self.add(path), ["Green"])

    def test_a_copy_that_fails_leaves_no_half_theme(self):
        make_theme(self.work, "Green")
        package = themes.open_package(self.work, None)
        def fail():
            raise OSError(5, "Input/output error")
        package.files[".rockbox/wps/Green.wps".removeprefix(".rockbox/")] = fail
        with self.assertRaises(OSError):
            themes.install(themes.collect(self.ipod), package)
        self.assertIsNone(themes.collect(self.ipod).theme("Green"))
        self.assertFalse([f for f in listing(self.ipod) if f.endswith(".part")])


class Previews(unittest.TestCase):
    SKIN = """# a comment
%xl(B,battery.bmp,0,0,2)
%?if(%cs, =, 1)<%VI(main)%Vd(title)|%VI(other)>
%V(0,0,40,10,-)%Vf(ff0000)
%dr(0,0,4,4,00ff00)
%Vl(title,-20,0,20,10,-)%Vf(ffffff)
%xd(B,%bl)
%Vi(main,0,20,64,-,-)%Vf(0000ff)
%Vi(other,0,0,1,1,-)
"""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = self.dir.name
        write(self.root, ".rockbox/themes/T.cfg", "sbs: /.rockbox/wps/T.sbs\nfont: /.rockbox/fonts/8-T.fnt\nshow icons: off\n"
              "background color: 102030\nselector type: bar (color)\nline selector start color: aabbcc\n")
        write(self.root, ".rockbox/wps/T.sbs", self.SKIN)
        # 8 × 8 letters, all solid
        write(self.root, ".rockbox/fonts/8-T.fnt", b"RB12" + struct.pack("<4H6I", 8, 8, 7, 0, 32, 32, 96, 96 * 8, 0, 0)
              + b"\xff" * 96 * 8)
        pixels = bytes((0, 0, 200)) * 4 * 4 + bytes((0, 200, 0)) * 4 * 4  # red below, green above; stored upside down
        write(self.root, ".rockbox/wps/T/battery.bmp", b"BM" + struct.pack("<IIIIiiHHIIiiII", 54 + len(pixels), 0, 54, 40,
              4, 8, 1, 24, 0, len(pixels), 0, 0, 0, 0) + pixels)

    def pixel(self, picture, x, y):
        width, _, data = picture
        return tuple(data[(y * width + x) * 3:][:3])

    def test_render(self):
        collection = themes.collect(self.root)
        picture = preview.Renderer(self.root, collection.themes[0].settings, collection.files, (64, 48)).render()
        self.assertEqual(picture[:2], (64, 48))
        self.assertEqual(self.pixel(picture, 1, 1), (0, 255, 0))         # the box
        self.assertEqual(self.pixel(picture, 30, 15), (0x10, 0x20, 0x30))  # the background
        self.assertEqual(self.pixel(picture, 45, 1), (200, 0, 0))        # the battery's last picture
        self.assertEqual(self.pixel(picture, 63, 21), (0xAA, 0xBB, 0xCC))  # the selected line
        self.assertEqual(self.pixel(picture, 1, 29), (0, 0, 255))        # the next one's text

    def test_damaged(self):
        """Whatever is in a theme, there is a picture or none, never an error."""
        collection = themes.collect(self.root)
        files = [os.path.join(self.root, ".rockbox", path) for path, _ in collection.files.values()]
        rng = random.Random(2)
        for _ in range(400):
            path = rng.choice(files)
            with open(path, "rb") as f:
                good = f.read()
            bad = bytearray(good)
            for _ in range(rng.randint(1, 8)):
                bad[rng.randrange(len(bad))] = rng.choice(b"%?<>|(),;-9\0\xff\n" + bytes([rng.randrange(256)]))
            write(self.root, path, bytes(bad[:rng.randint(1, len(bad))] if rng.random() < 0.3 else bad))
            collection = themes.collect(self.root)
            for theme in collection.themes:
                picture = preview.render(self.root, theme, collection.files, (64, 48))
                self.assertTrue(picture is None or len(picture[2]) == 64 * 48 * 3)
            write(self.root, path, good)


if __name__ == "__main__":
    unittest.main()
