import errno
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

import mutagen
import mutagen.flac
import mutagen.mp4
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ipod_companion import disk, music, themes  # noqa: E402
from test_reading import make_database, read, write  # noqa: E402

CODECS = {"flac": ["-c:a", "flac"], "m4a": ["-c:a", "aac"], "mp3": ["-c:a", "libmp3lame"], "opus": ["-c:a", "libopus"],
          "ogg": ["-c:a", "libvorbis"], "wav": ["-c:a", "pcm_s16le"]}


def picture(color="red", size=(1200, 1200), kind="JPEG", **options):
    out = io.BytesIO()
    Image.new("RGBA" if kind == "PNG" else "RGB", size, color).save(out, kind, **options)
    return out.getvalue()


def sound(path, tone=440, seconds=1, rate=44100, codec=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    codec = codec or CODECS[path.rsplit(".", 1)[1].lower()]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=f={tone}:d={seconds}:r={rate}", *codec,
                    "-f", {"m4a": "ipod"}.get(path[-3:].lower(), path.rsplit(".", 1)[1].lower()), path], check=True)


def song(path, cover=None, mime="image/jpeg", tone=440, seconds=1, **tags):
    sound(path, tone, seconds)
    file = mutagen.File(path, easy=not path.endswith(".flac"))
    for key, value in tags.items():
        file[key] = str(value)
    file.save()
    if cover:
        file = mutagen.File(path)
        if isinstance(file, mutagen.flac.FLAC):
            p = mutagen.flac.Picture()
            p.type, p.mime, p.data = 3, mime, cover
            file.add_picture(p)
        elif isinstance(file, mutagen.mp4.MP4):
            file["covr"] = [mutagen.mp4.MP4Cover(cover)]
        else:
            file.tags.add(mutagen.id3.APIC(mime=mime, type=3, data=cover))
        file.save()
    return path


def audio(path):
    return subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a", "-f", "md5", "-"], check=True,
                          capture_output=True, text=True).stdout


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.pc = os.path.join(folder.name, "ipod"), os.path.join(folder.name, "pc")
        write(self.root, ".rockbox/config.cfg", b"volume: -30\r\n")
        write(self.root, ".rockbox/rockbox.ipod", b"boot")
        os.environ["XDG_CACHE_HOME"] = os.path.join(folder.name, "cache")

    def add(self, *names, **options):
        return music.add(self.root, [os.path.join(self.pc, n) for n in names], music.Options(**options))

    def path(self, name):
        return os.path.join(self.pc, name)

    def files(self):
        top = os.path.join(self.root, "Music")
        return sorted(os.path.relpath(os.path.join(d, n), top) for d, _, names in os.walk(top) for n in names)


class Music(Case):
    def test_names(self):
        for name, wanted in (("AC/DC", "AC_DC"), ("What?", "What"), ("T.N.T.", "T.N.T"), ("a : b", "a b"), ("...", ""),
                             ("é", "é"), ("a\nb", "a_b"), ("  x  ", "x"), ("Who? ", "Who")):
            self.assertEqual(music.clean(name), wanted)
        path = music._fit(["Music", "歌" * 90, "い" * 90], "う" * 90, ".flac")
        self.assertLessEqual(len(path.encode()), music.LONGEST_PATH)
        self.assertTrue(path.startswith("Music/歌") and path.endswith("う.flac"))
        with self.assertRaises(music.MusicError):
            music._fit(["a"] * 200, "b", ".flac")

    def test_every_kind(self):
        for kind in ("flac", "m4a", "mp3", "opus", "ogg"):
            song(self.path(f"in/{kind}.{kind}"), picture() if kind in ("flac", "m4a", "mp3") else None,
                 title=kind, artist="Band", album="Album", tracknumber="3/9")
        write(self.pc, "in/folder.png", picture("red", kind="PNG"))
        before = {n: read(self.path("in/" + n)) for n in os.listdir(self.path("in"))}
        result = self.add("in")
        self.assertEqual(result.problems, [])
        self.assertEqual(self.files(), sorted(["Band/Album/cover.jpg"] + [f"Band/Album/03 {k}.{k}" for k in
                                                                          ("flac", "m4a", "mp3", "ogg", "opus")]))
        for kind in ("flac", "m4a", "mp3", "opus", "ogg"):
            there = os.path.join(self.root, f"Music/Band/Album/03 {kind}.{kind}")
            self.assertEqual(audio(there), audio(self.path(f"in/{kind}.{kind}")))
            tags, file = music.read_tags(there)
            self.assertEqual((tags.title, tags.artist, tags.album, tags.track), (kind, "Band", "Album", 3))
            if kind in ("flac", "m4a", "mp3"):
                data, neat = music._embedded(file)
                self.assertTrue(neat)
                self.assert_shown(data, 320)
        self.assert_shown(read(os.path.join(self.root, "Music/Band/Album/cover.jpg")), 320)
        self.assertEqual(before, {n: read(self.path("in/" + n)) for n in os.listdir(self.path("in"))})
        self.assertEqual(os.listdir(os.path.join(os.environ["XDG_CACHE_HOME"], "ipod-companion")), [])

    def assert_shown(self, data, size):
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual((image.format, max(image.size), image.info.get("progressive")), ("JPEG", size, None))
            self.assertTrue(all(max(layer[1:3]) <= 2 for layer in image.layer))

    def test_covers(self):
        good = picture(size=(300, 200))
        self.assertIs(music.make_cover(good, 320), good)
        self.assertIs(music.make_cover(good, 0), good)
        for bad in (picture(size=(100, 100), progressive=True), picture(kind="PNG", size=(100, 100)),
                    picture(size=(100, 100), subsampling="4:1:1")):
            self.assert_shown(music.make_cover(bad, 320), 100)
        self.assert_shown(music.make_cover(picture(size=(1000, 500)), 500), 500)
        self.assertIsNone(music.make_cover(good[:200], 320))
        self.assertIsNone(music.make_cover(b"no picture", 320))
        self.assertTrue(music._alike(picture(), picture(size=(300, 300), quality=40)))
        self.assertFalse(music._alike(picture(), picture("blue")))

    # what went wrong in ipod-sc

    def test_skipping(self):
        for n in (1, 2):
            song(self.path(f"in/{n}.flac"), picture(), title=f"S{n}", artist="Band", album="Album")
        self.assertEqual(len(self.add("in").added), 2)
        again = self.add("in")
        self.assertEqual((again.added, again.replaced, len(again.present)), ([], [], 2))
        third = self.add("in", replace=True, cover_size=500)
        self.assertEqual((third.added, len(third.replaced), third.covers), ([], 2, []))
        self.assertEqual(self.files(), ["Band/Album/S1.flac", "Band/Album/S2.flac", "Band/Album/cover.jpg"])
        self.assert_shown(read(os.path.join(self.root, "Music/Band/Album/cover.jpg")), 500)

    def test_skipping_with_the_database(self):
        old = song(self.path("old.flac"), title="Song", artist="Band", album="Album")
        write(self.root, "Music/Band/Album/Song/Band - Song.flac", read(old))
        make_database(self.root, [("Band", "Album", "Song", "/<HDD0>/Music/Band/Album/Song/Band - Song.flac", 1000)])
        self.assertEqual(list(music.rockbox.songs(self.root)),
                         [("Music/Band/Album/Song/Band - Song.flac", "Band", "Song", "Album", 1.0)])
        self.assertEqual(self.add("old.flac").present, ["old.flac"])
        self.assertEqual(self.add("old.flac", replace=True).replaced, ["Music/Band/Album/Song/Band - Song.flac"])
        os.unlink(os.path.join(self.root, "Music/Band/Album/Song/Band - Song.flac"))  # the database is behind
        self.assertEqual(self.add("old.flac").added, ["Music/Band/Album/Song.flac"])

    def test_names_that_clash(self):
        song(self.path("in/Who/What.flac"), tone=440, title="What", artist="Who", album="A")
        song(self.path("in/Who?/What?.flac"), tone=880, seconds=9, title="What?", artist="Who?", album="A")
        song(self.path("in/WHO/what.flac"), tone=990, seconds=5, title="what", artist="WHO", album="A")
        result = self.add("in")
        self.assertEqual((len(result.added), result.problems), (3, []))
        sounds = {audio(os.path.join(self.root, p)) for p in result.added}
        self.assertEqual(len(sounds), 3)
        self.assertEqual(len({p.lower() for p in self.files()}), len(self.files()))
        self.assertFalse(any(c in p for p in self.files() for c in '?:*"<>|'))

    def test_songs_that_only_look_the_same(self):
        song(self.path("in/1.flac"), tone=440, title="What", artist="Who", album="A")
        song(self.path("in/2.flac"), tone=880, title="What?", artist="Who", album="A")
        for replace in (False, True):
            result = self.add("in", replace=replace)
            self.assertEqual(self.files(), ["Who/A/What (2).flac", "Who/A/What.flac"])
            for path, original in zip(result.added or result.replaced, ("in/1.flac", "in/2.flac")):
                self.assertEqual(audio(os.path.join(self.root, path)), audio(self.path(original)))
        # the same one twice
        shutil.copy(self.path("in/1.flac"), self.path("in/3.flac"))
        result = self.add("in", replace=True)
        self.assertEqual((len(result.replaced), result.present), (2, ["3.flac"]))

    def test_unplugged(self):
        for n in range(3):
            song(self.path(f"in/{n}.flac"), title=f"S{n}", artist="Band", album="Album")
        real = music._copy
        self.addCleanup(setattr, music, "_copy", real)

        def unplugged(*args):
            real(*args)
            shutil.rmtree(self.root)
        music._copy = unplugged
        result = self.add("in")
        self.assertEqual(result.problems, [("Your music", "the connection to your iPod was lost")])
        self.assertFalse(os.path.exists(self.root))

    def test_unplugged_while_copying(self):
        for n in range(3):
            song(self.path(f"in/{n}.flac"), title=f"S{n}", artist="Band", album="Album")
        self.addCleanup(setattr, music, "_copy", music._copy)

        def unplugged(*args):
            raise OSError(errno.ENODEV, "No such device")
        music._copy = unplugged
        self.assertEqual(self.add("in").problems, [("Your music", "the connection to your iPod was lost")])

    def test_without_tags(self):
        sound(self.path("in/Old Tape/a.flac"))
        song(self.path("in/Old Tape/b.flac"), picture(), title="B", artist="Band")
        sound(self.path("in/Old Tape/c.wav"), 440)
        sound(self.path("other/Old Tape/c.wav"), 441)
        result = self.add("in", "other/Old Tape")
        self.assertEqual(result.problems, [])
        self.assertEqual(self.files(), ["Band/Unknown Album/B.flac", "Band/Unknown Album/cover.jpg",
                                        "Unknown Artist/Old Tape/a.flac", "Unknown Artist/Old Tape/c (2).wav",
                                        "Unknown Artist/Old Tape/c.wav"])
        # as long as the other one, but not the same
        sound(self.path("third/Old Tape/c.wav"), 442)
        self.assertEqual(self.add("third/Old Tape").added, ["Music/Unknown Artist/Old Tape/c (3).wav"])
        self.assertEqual(self.add("third/Old Tape").present, ["c.wav"])

    def test_capitals_and_odd_files(self):
        sound(self.path("in/A.FLAC"))
        write(self.pc, "in/broken.flac", b"nothing")
        write(self.pc, "in/empty.mp3", b"")
        write(self.pc, "in/bought.m4p", b"x")
        write(self.pc, "in/big.dsf", b"x")
        write(self.pc, "in/._A.FLAC", b"x")
        write(self.pc, "in/notes.txt", b"x")
        result = self.add("in")
        self.assertEqual(self.files(), ["Unknown Artist/in/A.flac"])
        self.assertEqual({n for n, _ in result.problems}, {"broken.flac", "empty.mp3", "bought.m4p", "big.dsf"})

    def test_discs_and_compilations(self):
        song(self.path("in/1.flac"), picture("red"), title="One", artist="X", album="Hits", albumartist="Various",
             tracknumber=1, discnumber="2/2")
        song(self.path("in/2.flac"), picture("blue"), title="Two", artist="Y", album="Hits", compilation=1, tracknumber=2)
        song(self.path("in/3.flac"), picture("lime"), title="Three", artist="Z", album="Hits", compilation=1, tracknumber=3)
        self.add("in")
        self.assertEqual(self.files(), ["Various Artists/Hits/02 Two.flac", "Various Artists/Hits/03 Three.flac",
                                        "Various Artists/Hits/03 Three.jpg", "Various Artists/Hits/cover.jpg",
                                        "Various/Hits/2-01 One.flac", "Various/Hits/cover.jpg"])

    def test_zip(self):
        song(self.path("x.flac"), title="X", artist="Band", album="Album")
        with zipfile.ZipFile(self.path("album.zip"), "w") as z:
            z.write(self.path("x.flac"), "../../x.flac")
            z.writestr("cover.jpg", picture())
            z.writestr("__MACOSX/._x.flac", b"x")
        self.assertEqual(music.kind(self.path("album.zip")), "music")
        self.assertEqual(self.add("album.zip").problems, [])
        self.assertEqual(self.files(), ["Band/Album/X.flac", "Band/Album/cover.jpg"])
        write(self.pc, "bad.zip", b"PK nothing")
        self.assertEqual(self.add("bad.zip").problems, [("bad.zip", "the file is damaged")])

    def test_music_or_theme(self):
        write(self.pc, "theme/.rockbox/wps/a.wps")
        write(self.pc, "theme/click.wav")
        write(self.pc, "papers/a.txt")
        write(self.pc, "songs/deep/a.MP3")
        write(self.pc, "font/a.fnt")
        self.assertEqual([music.kind(self.path(p)) for p in ("theme", "papers", "songs", "font", "gone")],
                         ["theme", "", "music", "theme", ""])

    def test_shrinking(self):
        for name, rate, codec in (("a.flac", 96000, ["-c:a", "flac", "-sample_fmt", "s32"]),
                                  ("b.flac", 88200, ["-c:a", "flac"]), ("c.flac", 44100, ["-c:a", "flac"]),
                                  ("d.m4a", 96000, ["-c:a", "alac", "-sample_fmt", "s32p"]), ("e.m4a", 96000, None)):
            sound(self.path("in/" + name), rate=rate, codec=codec)
            file = mutagen.File(self.path("in/" + name), easy=name.endswith("m4a"))
            file["title"], file["artist"], file["album"] = name[0], "Band", "Album"
            if name == "a.flac":
                file["replaygain_track_gain"], file["genre"] = "-7 dB", ["Rock", "Pop"]
            file.save()
        result = self.add("in", smaller=True)
        self.assertEqual((result.problems, result.converted, len(result.added)), ([], 3, 5))
        found = {n: mutagen.File(os.path.join(self.root, "Music/Band/Album", n)) for n in os.listdir(
            os.path.join(self.root, "Music/Band/Album"))}
        self.assertEqual({n[0]: (f.info.sample_rate, f.info.bits_per_sample) for n, f in found.items()},
                         {"a": (48000, 16), "b": (44100, 16), "c": (44100, 16), "d": (48000, 16), "e": (96000, 16)})
        self.assertEqual((found["a.flac"]["genre"], found["a.flac"]["replaygain_track_gain"]), (["Rock", "Pop"], ["-7 dB"]))
        self.assertAlmostEqual(found["a.flac"].info.length, 1, 2)

    def test_stopping_and_undoing(self):
        for n in range(3):
            song(self.path(f"in/{n}.flac"), picture(), title=f"S{n}", artist="Band", album="Album")
        write(self.root, "Music/Other/a.mp3")
        asked = []

        def cancelled():
            asked.append(1)
            return len(self.files()) > 2
        result = music.add(self.root, [self.path("in")], music.Options(), cancelled=cancelled)
        self.assertEqual((result.cancelled, len(result.added)), (True, 1))
        self.assertFalse(os.path.exists(os.path.join(self.root, music.PART)))
        music.undo(self.root, result)
        self.assertEqual(self.files(), ["Other/a.mp3"])
        self.assertEqual(os.listdir(os.path.join(self.root, "Music")), ["Other"])

    def test_interrupted(self):
        mark = os.path.join(self.root, disk.MARK)
        with disk.writing(self.root):
            with disk.writing(self.root):  # two at the same time
                self.assertTrue(os.path.exists(mark))
            self.assertTrue(os.path.exists(mark))
            self.assertFalse(disk.interrupted(self.root))  # it is this app
        self.assertFalse(os.path.exists(mark) or disk.interrupted(self.root))
        for left in (disk.MARK, disk.PART):
            write(self.root, left, b"")
            self.assertTrue(disk.interrupted(self.root))
            disk.repaired(self.root)
            self.assertFalse(disk.interrupted(self.root))
        with mock.patch.object(disk, "_sync", lambda _: False):  # pulled out: not everything was written
            with self.assertRaises(OSError), disk.writing(self.root):
                raise OSError(errno.EIO, "Input/output error")
        self.assertTrue(disk.interrupted(self.root))

    def test_everything_is_marked(self):
        seen = []
        real = disk.writing

        def writing(root):
            seen.append(root)
            return real(root)
        song(self.path("lib/a.flac"), title="A", artist="B", album="C")
        with mock.patch.object(music, "writing", writing):
            result = self.add("lib")
            music.undo(self.root, result)
            music.sync_folders(self.root, [self.path("lib")], {}, music.Options())
            music.remove(self.root, result.added)
            music.set_updates_itself(self.root, True, False)
            music.sync_folders(self.root, [self.path("gone")], {}, music.Options())  # nothing to do
        self.assertEqual(len(seen), 5)
        self.assertEqual((self.files(), os.path.exists(os.path.join(self.root, disk.MARK))), ([], False))

    def test_connected_again_while_a_copy_ends(self):
        song(self.path("a.flac"), title="A", artist="Band", album="Album")
        asked = []

        def cancelled():
            asked.append(1)
            if len(asked) == 3:  # while it is copied
                self.assertTrue(os.path.exists(os.path.join(self.root, disk.PART)))
                os.rename(self.root, self.root + "-before")
                write(self.root, music.PART, b"left on the disk")
            return len(asked) >= 3
        result = music.add(self.root, [self.path("a.flac")], music.Options(), cancelled=cancelled, gone=lambda: True)
        self.assertTrue(result.lost)
        self.assertEqual(read(os.path.join(self.root, music.PART)), b"left on the disk")

    def test_read_only(self):
        for n in range(3):
            song(self.path(f"in/{n}.flac"), title=f"S{n}", artist="Band", album="Album")
        self.addCleanup(setattr, music, "_copy", music._copy)

        def refused(*args):
            raise OSError(errno.EROFS, "Read-only file system")
        music._copy = refused
        self.assertEqual(self.add("in").problems, [("Your music", "your iPod can only be read now. It needs a repair")])

    def test_full(self):
        for n in range(3):
            song(self.path(f"in/{n}.flac"), title=f"S{n}", artist="Band", album="Album")
        real = os.statvfs
        self.addCleanup(setattr, os, "statvfs", real)
        os.statvfs = lambda path: type("S", (), {"f_bavail": 10, "f_frsize": 512})
        self.assertEqual(self.add("in").problems, [("0.flac and 2 more", "there isn’t enough space on your iPod")])
        self.assertEqual(self.files(), [])

    def test_from_the_ipod_itself(self):
        write(self.root, "Music/a.mp3")
        self.assertEqual(music.add(self.root, [os.path.join(self.root, "Music")], music.Options()).problems,
                         [("Music", "it is already on your iPod")])

    def test_updating_the_library(self):
        program = os.path.join(self.root, ".rockbox/rockbox.ipod")
        os.utime(program, (1, 1))
        self.assertFalse(music.updates_itself(self.root))
        music.set_updates_itself(self.root, True, running=False)
        self.assertTrue(music.updates_itself(self.root))
        self.assertEqual(os.path.getmtime(program), 1)
        self.assertEqual(themes.current_settings(self.root), {"volume": "-30", "tagcache_autoupdate": "on"})
        song(self.path("a.flac"), title="A", artist="B", album="C")
        music.add(self.root, [self.path("a.flac")], music.Options(), running=True)
        self.assertGreater(os.path.getmtime(program), 1)
        music.set_updates_itself(self.root, False, running=False)
        self.assertFalse(music.updates_itself(self.root))

    def test_options(self):
        path = self.path("music.json")
        self.assertEqual(music.Options.load(path), music.Options())
        write(self.pc, "music.json", b'{"by_tags": false, "cover_size": 0, "smaller": true}')  # from 0.3
        self.assertEqual(music.Options.load(path), music.Options(cover_size=0, smaller=True))
        write(self.pc, "music.json", b'["odd"]')
        self.assertEqual(music.Options.load(path), music.Options())


class Sync(Case):
    entries = None

    def sync(self, *folders, kept=lambda path: False, cancelled=lambda: False, **options):
        result = music.sync_folders(self.root, [self.path(f) for f in folders or ("lib",)], self.entries or {},
                                    music.Options(**options), kept=kept, cancelled=cancelled)
        self.entries = result.entries
        return result

    def songs(self, *numbers, folder="lib", **tags):
        for n in numbers:
            song(self.path(f"{folder}/{n}.flac"), picture(), **{"title": f"S{n}", "artist": "Band", "album": "Album", **tags})

    def test_sync(self):
        self.songs(1, 2)
        write(self.pc, "lib/.Trash-1000/files/old.mp3", b"thrown away")
        first = self.sync()
        self.assertEqual((len(first.added), first.problems, first.gone), (2, [], {}))
        self.assertEqual(self.files(), ["Band/Album/S1.flac", "Band/Album/S2.flac", "Band/Album/cover.jpg"])
        again = self.sync()
        self.assertEqual((again.added, again.replaced, again.present, again.unchanged), ([], [], [], 2))
        self.songs(3)
        self.assertEqual(self.sync().added, ["Music/Band/Album/S3.flac"])
        os.unlink(os.path.join(self.root, "Music/Band/Album/S3.flac"))  # deleted on the iPod: it comes back
        self.assertEqual(self.sync().added, ["Music/Band/Album/S3.flac"])

    def test_sync_gone(self):
        self.songs(1, 2, 3)
        self.songs(9, folder="hand")
        self.add("hand")
        self.sync()
        os.unlink(self.path("lib/1.flac"))
        os.rename(self.path("lib/2.flac"), self.path("lib/renamed.flac"))
        result = self.sync()
        self.assertEqual(result.gone, {self.path("lib/1.flac"): "Music/Band/Album/S1.flac"})
        self.assertEqual(result.present, ["renamed.flac"])
        self.assertEqual(self.sync().gone, result.gone)  # until it is decided
        self.assertEqual(self.sync(kept=lambda path: path.endswith("S1.flac")).gone, {})
        self.assertNotIn(self.path("lib/1.flac"), self.entries)
        music.remove(self.root, result.gone.values())
        self.assertEqual(self.files(), ["Band/Album/S2.flac", "Band/Album/S3.flac", "Band/Album/S9.flac",
                                        "Band/Album/cover.jpg"])
        music.remove(self.root, ["Music/Band/Album/S2.flac", "Music/Band/Album/S3.flac", "Music/Band/Album/S9.flac",
                                 "../pc/lib/3.flac", ".rockbox/config.cfg", "Music"])
        self.assertEqual((self.files(), os.listdir(os.path.join(self.root, "Music"))), ([], []))
        self.assertTrue(os.path.exists(self.path("lib/3.flac")))
        self.assertTrue(os.path.exists(os.path.join(self.root, ".rockbox/config.cfg")))

    def test_sync_missing_folders(self):
        self.songs(1)
        self.songs(2, folder="disk")
        self.sync("lib", "disk")
        shutil.rmtree(self.path("disk"))
        for _ in range(2):  # not there, then there but empty, like where a disk was
            result = self.sync("lib", "disk")
            self.assertEqual((result.gone, result.missing, len(self.entries)), ({}, [self.path("disk")], 2))
            os.makedirs(self.path("disk"), exist_ok=True)
        self.songs(1, folder="locked/a")
        self.songs(2, folder="locked/b")
        self.sync("locked")
        real = os.scandir
        self.addCleanup(setattr, os, "scandir", real)

        def scandir(path):
            if str(path).endswith("locked/b"):
                raise PermissionError(errno.EACCES, "Permission denied", path)
            return real(path)
        os.scandir = scandir
        self.assertEqual(self.sync("locked").gone.keys() & {self.path("locked/b/2.flac")}, set())

    def test_sync_folders_in_each_other(self):
        self.songs(1, folder="lib/a")
        self.songs(1, folder="other")
        result = self.sync("lib", "lib/a", "other")
        self.assertEqual((len(result.added), len(result.present), len(self.entries)), (1, 1, 2))
        shutil.rmtree(self.path("other"))
        self.assertEqual(self.sync("lib").gone, {})  # the same song is still in the first one

    def test_sync_changes(self):
        self.songs(1, 2)
        self.sync()
        path = self.path("lib/1.flac")
        file = mutagen.File(path)
        file["title"], file["album"] = "New", "Other"
        file.save()
        result = self.sync()
        self.assertEqual((result.outdated, result.added, result.gone), (["1.flac"], [], {}))
        result = self.sync(replace=True)
        self.assertEqual((result.added, result.replaced, result.unchanged), (["Music/Band/Other/New.flac"], [], 1))
        self.assertEqual(self.files(), ["Band/Album/S2.flac", "Band/Album/cover.jpg", "Band/Other/New.flac",
                                        "Band/Other/cover.jpg"])
        # only the letters of the title: it stays where it was
        file["title"] = "New?"
        file.save()
        self.assertEqual(self.sync(replace=True).replaced, ["Music/Band/Other/New.flac"])
        self.assertEqual(music.read_tags(os.path.join(self.root, "Music/Band/Other/New.flac"))[0].title, "New?")
        self.assertEqual(len(self.files()), 4)

    def test_sync_other_choices(self):
        self.songs(1)
        sound(self.path("lib/high.flac"), rate=96000)
        song(self.path("lib/plain.mp3"), title="P", artist="Q", album="R")
        self.sync()
        self.assertEqual(self.sync(cover_size=500).unchanged, 3)  # nothing is to be replaced
        self.assertEqual(self.sync(cover_size=500, replace=True).replaced, ["Music/Band/Album/S1.flac"])
        self.assertEqual(self.sync(cover_size=500, replace=True).unchanged, 3)
        self.assertEqual(self.sync(cover_size=500, replace=True, smaller=True).replaced,
                         ["Music/Unknown Artist/Unknown Album/high.flac"])
        self.assertEqual(self.sync(cover_size=500, replace=True, smaller=True).unchanged, 3)

    def test_sync_takes_over_what_is_there(self):
        self.songs(1)
        self.add("lib")
        result = self.sync()
        self.assertEqual((result.added, result.present, len(self.entries)), ([], ["1.flac"], 1))
        self.assertEqual(self.sync(replace=True).replaced, ["Music/Band/Album/S1.flac"])  # once: it isn't known how it was made
        self.assertEqual(self.sync(replace=True).unchanged, 1)
        os.unlink(self.path("lib/1.flac"))
        self.songs(2)
        self.assertEqual(list(self.sync().gone.values()), ["Music/Band/Album/S1.flac"])

    def test_sync_stopped(self):
        self.songs(1, 2, 3)
        result = self.sync(cancelled=lambda: len(self.files()) > 1)
        self.assertEqual((result.cancelled, len(self.entries)), (True, 1))
        os.unlink(self.path("lib/1.flac"))
        self.assertEqual(self.sync(cancelled=lambda: True).gone, {})
        self.assertEqual(len(self.sync().gone), 1)


if __name__ == "__main__":
    unittest.main()
