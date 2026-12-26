import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ipod_companion import computer, music  # noqa: E402
from test_reading import read, write  # noqa: E402


class Computer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ipod, self.one, self.two = (os.path.join(folder.name, n) for n in ("ipod", "one", "two"))
        os.makedirs(self.ipod)
        self.be(b"1" * 32)

    def be(self, machine):
        patch = mock.patch.object(computer, "machine_id", lambda: machine)
        patch.start()
        self.addCleanup(patch.stop)

    def new(self, base, folder="/home/a/Music"):
        setup = computer.load(self.ipod, "0001", base)
        setup.folders, setup.auto, setup.options = [folder], True, music.Options(500, True, True)
        setup.songs = {folder + "/x \udcff.flac": [1, 2, "Music/A/B/X.flac", 500, None]}
        self.save(setup, base)
        return setup

    def save(self, setup, base):
        setup.save(base)
        computer.save_copy(self.ipod, setup.copy_for_ipod())

    def on_ipod(self):
        return b"".join(name.encode() + read(os.path.join(d, name)) for d, _, names in os.walk(self.ipod) for name in names)

    def test_saved_in_both_places(self):
        self.assertEqual(computer.load(self.ipod, "0001", self.one).options, music.Options())
        setup = self.new(self.one)
        again = computer.load(self.ipod, "0001", self.one)
        self.assertEqual((again.dump(), again.copied, again.restored), (setup.dump(), True, False))
        # readable here, not on the iPod
        self.assertEqual(json.loads(read(os.path.join(self.one, "ipods", setup.ipod + ".json")))["folders"], ["/home/a/Music"])
        self.assertEqual(os.stat(os.path.join(self.one, "ipods")).st_mode & 0o777, 0o700)
        for secret in (b"/home", b"Music", b"cover_size", b"folders", b"1" * 32):
            self.assertNotIn(secret, self.on_ipod())

    def test_restored_from_the_ipod(self):
        setup = self.new(self.one)
        back = computer.load(self.ipod, "0001", self.two)  # as if its own copy was lost
        self.assertEqual((back.dump(), back.restored), (setup.dump(), True))
        write(self.one, f"ipods/{setup.ipod}.json", b"{damaged")
        self.assertEqual(computer.load(self.ipod, "0001", self.one).dump(), setup.dump())
        # the computer's own is the one that counts
        setup.auto = False
        setup.save(self.one)
        there = computer.load(self.ipod, "0001", self.one)
        self.assertEqual((there.auto, there.copied), (False, False))

    def test_only_for_this_computer(self):
        setup = self.new(self.one)
        name = os.path.join(self.ipod, computer._file(setup.ipod, ".bin"))
        blob = read(name)
        self.assertEqual(computer.decrypt(setup.ipod, blob), setup.dump())
        self.assertNotEqual(computer.encrypt(setup.ipod, setup.dump()), blob)  # never the same twice
        self.assertIsNone(computer.decrypt("0" * 32, blob))
        self.assertIsNone(computer.decrypt(setup.ipod, blob[:-1] + bytes([blob[-1] ^ 1])))
        self.assertIsNone(computer.decrypt(setup.ipod, blob[:20]))
        with mock.patch("os.getuid", lambda: 4242):
            self.assertIsNone(computer.decrypt(setup.ipod, blob))
        self.be(b"2" * 32)
        self.assertIsNone(computer.decrypt(setup.ipod, blob))
        other = computer.load(self.ipod, "0001", self.two)
        self.assertEqual((other.ipod, other.folders, other.options, other.restored), (setup.ipod, [], music.Options(), False))
        # both can keep theirs on it
        self.new(self.two, "/home/b/Songs")
        self.assertEqual(len(os.listdir(os.path.join(self.ipod, computer.COMPUTERS))), 4)
        self.be(b"1" * 32)
        self.assertEqual(computer.load(self.ipod, "0001", self.one + "x").folders, ["/home/a/Music"])

    def test_synced_by_others(self):
        setup = self.new(self.one)
        self.assertFalse(computer.synced_by_others(self.ipod, setup.ipod)("Music/A/B/X.flac"))
        self.be(b"2" * 32)
        self.assertTrue(computer.synced_by_others(self.ipod, setup.ipod)("Music/a/b/x.FLAC"))
        self.assertFalse(computer.synced_by_others(self.ipod, setup.ipod)("Music/A/B/Y.flac"))

    def test_erased_ipod(self):
        setup = self.new(self.one)
        os.rename(self.ipod, self.ipod + "-old")
        os.makedirs(self.ipod)
        self.assertEqual(computer.load(self.ipod, "0001", self.one).ipod, setup.ipod)
        self.assertNotEqual(computer.load(self.ipod, "0002", self.one).ipod, setup.ipod)
        self.assertNotEqual(computer.load(self.ipod, "", self.one).ipod, setup.ipod)

    def test_without_a_machine_id(self):
        self.be(b"")
        setup = computer.load(self.ipod, "0001", self.one)
        setup.save(self.one)
        with self.assertRaises(OSError):
            computer.save_copy(self.ipod, setup.copy_for_ipod())
        write(self.ipod, computer.ID, setup.ipod)
        self.assertEqual(computer.load(self.ipod, "0001", self.one).ipod, setup.ipod)

    def test_folders(self):
        setup = computer.Setup(folders=["/a/Music", "/a/Music 2", "/a/Music/Sub"],
                               songs={p: [1, 2, p, None, None] for p in ("/a/Music/1", "/a/Music 2/2", "/a/Music/Sub/3")})
        self.assertTrue(setup.holds("/a/Music/x/y.mp3"))
        self.assertFalse(setup.holds("/a/Musical.mp3"))
        setup.forget_folder("/a/Music")
        self.assertEqual(sorted(setup.songs), ["/a/Music 2/2", "/a/Music/Sub/3"])


if __name__ == "__main__":
    unittest.main()
