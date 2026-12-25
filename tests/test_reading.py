import os
import random
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ipod_companion import device, models, rockbox, storage  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
