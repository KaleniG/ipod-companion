import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ipod_companion import library, music, playlists, storage  # noqa: E402
from ipod_companion.choices import FILE, Choices, save  # noqa: E402
from ipod_companion.library import Song  # noqa: E402
from test_music import Case, audio, picture, song  # noqa: E402
from test_reading import make_database, read, write  # noqa: E402


def named(title, artist, album="", seconds=200):
    return Song(f"Music/{artist}/{title}.flac", title, artist, album, seconds)


class Similar(unittest.TestCase):
    def pairs(self, *songs):
        return [(a.title, b.title) for a, b in library.similar([named(*s) for s in songs])]

    def test_similar(self):
        for one, other in (
            (("She’s My Collar", "Gorillaz & Kali Uchis"), ("She’s My Collar", "Gorillaz feat. Kali Uchis")),
            (("PLAY", "Giga"), ("PLAY (instrumental)", "Giga")),
            (("Despicable", "grandson"), ("Despicable (Acoustic)", "Grandson")),
            (("Misty Memory (Day Version)", "MSR, Erik"), ("Misty Memory (Night Version)", "MSR, Erik")),
            (("Song - 2011 Remaster", "A"), ("song", "A")),
            (("Song - Live at Wembley", "A"), ("Song", "A")),
            (("Song feat. B", "A"), ("Song", "A, B")),
            (("ＢＥ　ＭＥ", "Doul"), ("Be Me", "Doul & 塞壬唱片-MSR")),
            (("曲（カバー）", "歌手"), ("曲", "歌手")),
            (("Same", "A", "One"), ("Same", "A", "Two")),
        ):
            self.assertEqual(len(self.pairs(one, other)), 1, (one, other))

    def test_different(self):
        for one, other in (
            (("Venom", "Eminem"), ("Venom", "Kairiki Bear")),
            (("Song (Part 1)", "A"), ("Song (Part 2)", "A")),
            (("Suite, Pt. II", "A"), ("Suite, Pt. III", "A")),
            (("Alive", "A"), ("Live", "A")),
            (("★", "A"), ("☆", "A")),
            (("(1)", "A"), ("(2)", "A")),
            (("Untitled", ""), ("Untitled", "")),
            (("Re-Live", "A"), ("Re", "A")),
        ):
            self.assertEqual(self.pairs(one, other), [], (one, other))
        self.assertEqual(len(self.pairs(("S", "A"), ("S (Live)", "A"), ("S (Demo)", "A"))), 3)
        self.assertEqual(len(self.pairs(*[("S", "A", "B")] * 5, ("S (Live)", "A"))), 5)  # not every copy with every other

    def test_choices(self):
        a, b, c = (named(t, "A").id for t in ("S", "S (Live)", "S (Demo)"))
        choices = Choices()
        self.assertEqual(choices.about(a, b), "")
        choices.postpone(a, b)
        choices.postpone(b, a)
        self.assertEqual((choices.about(b, a), len(choices.postponed)), ("postponed", 1))
        choices.keep_both(b, a)
        self.assertEqual((choices.about(a, b), choices.postponed), ("apart", []))
        self.assertEqual(choices.about([*a[:3], a[3] + 2], b), "apart")     # lengths are read a little differently
        self.assertEqual(choices.about([*a[:3], a[3] + 30], b), "")
        choices.merge(a, b)
        self.assertEqual((choices.stays_for(a), choices.stays_for(b), choices.about(a, b)), (b, None, ""))
        choices.merge(b, c)
        self.assertEqual((choices.stays_for(a), choices.stays_for(b)), (c, c))
        choices.merge(c, a)     # another way round after all
        self.assertEqual((choices.stays_for(a), choices.stays_for(b), choices.stays_for(c)), (None, a, a))
        choices.leave_out([a, a, b])
        self.assertEqual(len(choices.left_out), 2)
        choices.bring_back([a])
        self.assertEqual((choices.is_left_out(a), choices.is_left_out(b)), (False, True))


class OnIpod(Case):
    IPOD = "0" * 32

    def songs(self):
        return library.read(self.root, storage.measure(self.root).songs, self.IPOD)

    def put(self, *names, choices=None, **options):
        temporary = options.pop("temporary", False)
        result = music.add(self.root, [self.path(n) for n in names], music.Options(**options), songs=self.songs(),
                           choices=choices, temporary=temporary)
        library.remember(self.root, self.IPOD, result.tags)
        return result

    def lists(self):
        return {p.name: p.songs for p in playlists.read(self.root, [s.path for s in self.songs()])}

    def test_reading(self):
        write(self.root, "Music/Band/Album/Known.flac", b"not read, because Rockbox knows it")
        make_database(self.root, [("Band", "Album", "Known", "/<HDD0>/Music/Band/Album/Known.flac", 61000),
                                  ("Band", "Album", "Gone", "/<HDD0>/Music/Band/Album/Gone.flac", 1000)])
        later = os.path.getmtime(os.path.join(self.root, ".rockbox/database_idx.tcd")) + 10
        song(os.path.join(self.root, "Music/New.flac"), title="New", artist="B", album="C")
        os.utime(os.path.join(self.root, "Music/New.flac"), (later, later))
        for skipped in (".Trash-1000/files/x.mp3", "iPod_Control/Music/F00/ABCD.mp3"):
            write(self.root, skipped)
        write(self.root, "Music/broken.mp3")
        found = {s.title: s for s in self.songs()}
        self.assertEqual(set(found), {"Known", "New", "broken"})
        self.assertEqual((found["Known"].seconds, found["Known"].artist, round(found["New"].seconds)), (61, "Band", 1))
        self.assertEqual(found["New"].id, ["New", "B", "C", 1])
        # not read a second time
        real, music.read_tags = music.read_tags, None
        self.addCleanup(setattr, music, "read_tags", real)
        self.assertEqual({s.title for s in self.songs()}, set(found))

    def test_temporary(self):
        song(self.path("a.flac"), picture(), title="A", artist="Band", album="Album", tracknumber=1)
        song(self.path("b.flac"), picture("blue"), title="B", artist="Band", album="Album", tracknumber=2)
        self.put("a.flac")
        result = self.put("a.flac", "b.flac", temporary=True)
        self.assertEqual((result.present, result.added), (["a.flac"], ["Temporary/Band/Album/02 B.flac"]))
        self.assertEqual(self.lists(), {"Temporary Songs": ["Temporary/Band/Album/02 B.flac"]})
        library.set_kinds(songs := self.songs(), {"music/band/album/01 a.flac"}, lambda path: False)
        self.assertEqual({s.title: s.kind for s in songs}, {"A": "synced", "B": "temporary"})
        # uploaded for good: it moves
        playlists.save(self.root, "Mine", ["Temporary/Band/Album/02 B.flac", "Music/Band/Album/01 A.flac"])
        result = self.put("b.flac")
        self.assertEqual((result.promoted, result.added), (["b.flac"], []))
        self.assertEqual(self.files(), ["Band/Album/01 A.flac", "Band/Album/02 B.flac", "Band/Album/02 B.jpg",
                                        "Band/Album/cover.jpg"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "Temporary")))
        self.assertEqual(self.lists(), {"Mine": ["Music/Band/Album/02 B.flac", "Music/Band/Album/01 A.flac"]})
        self.assertEqual(self.put("b.flac", temporary=True).present, ["b.flac"])

    def test_keep(self):
        for n in (1, 2):
            song(self.path(f"in/{n}.flac"), picture(), title=f"S{n}", artist="Band", album="Album")
        self.put("in", temporary=True)
        music.keep(self.root, ["Temporary/Band/Album/S1.flac"], self.songs())
        self.assertEqual(self.files(), ["Band/Album/S1.flac", "Band/Album/cover.jpg"])
        self.assertEqual(self.lists(), {"Temporary Songs": ["Temporary/Band/Album/S2.flac"]})
        # there already: only one stays
        song(self.path("again/2.flac"), title="S2", artist="Band", album="Album")
        write(self.root, "Music/Band/Album/other.flac", read(self.path("again/2.flac")))
        self.assertEqual(music.keep(self.root, ["Temporary/Band/Album/S2.flac"], self.songs()),
                         {"Temporary/Band/Album/S2.flac": "Music/Band/Album/other.flac"})
        self.assertFalse(os.path.exists(os.path.join(self.root, "Temporary")))
        self.assertEqual(self.lists(), {})

    def test_replacing_a_temporary_song(self):
        song(self.path("a.flac"), picture(), title="A", artist="Band", album="Album")
        self.put("a.flac", temporary=True)
        result = self.put("a.flac", replace=True, cover_size=500)
        self.assertEqual((result.replaced, self.files()), (["Music/Band/Album/A.flac"], ["Band/Album/A.flac", "Band/Album/cover.jpg"]))
        self.assertEqual(self.put("a.flac", replace=True, temporary=True).present, ["a.flac"])

    def test_deleted_songs_stay_away(self):
        for n in (1, 2):
            song(self.path(f"lib/{n}.flac"), title=f"S{n}", artist="Band", album="Album")
        choices = Choices()

        def sync(entries):
            return music.sync_folders(self.root, [self.path("lib")], entries, music.Options(), songs=self.songs(), choices=choices)
        first = sync({})
        gone = next(s for s in self.songs() if s.title == "S1")
        self.assertEqual(music.remove(self.root, [gone.path]), [gone.path])
        choices.leave_out([gone.id])
        entries = {p: e for p, e in first.entries.items() if e[2] != gone.path}
        result = sync(entries)
        self.assertEqual((result.added, result.left_out, len(result.entries), result.unchanged), ([], ["1.flac"], 1, 1))
        # by hand it comes back
        result = self.put("lib/1.flac", choices=choices)
        self.assertEqual((len(result.added), result.brought_back), (1, [["S1", "Band", "Album", 1]]))

    def test_merging(self):
        song(self.path("lib/a.flac"), title="Song", artist="Band", album="Album", tone=440)
        song(self.path("lib/b.flac"), title="Song (Live)", artist="Band", album="Album", tone=880)
        song(self.path("lib/c.flac"), title="Other", artist="Band", album="Album")
        choices = Choices()

        def sync(entries, **options):
            return music.sync_folders(self.root, [self.path("lib")], entries, music.Options(**options), songs=self.songs(),
                                      choices=choices)
        entries = sync({}).entries
        [(a, b)] = library.similar(self.songs())
        self.assertEqual((a.title, b.title), ("Song", "Song (Live)"))
        playlists.save(self.root, "One", [a.path, b.path])
        playlists.save(self.root, "Two", [b.path])
        self.assertEqual(music.merge(self.root, b.path, a.path, self.songs()), a.path)
        choices.merge(b.id, a.id)
        self.assertEqual(self.lists(), {"One": [a.path], "Two": [a.path]})
        for options in ({}, {"replace": True}, {"replace": True, "cover_size": 500}):
            result = sync(entries, **options)
            entries = result.entries
            self.assertEqual((result.added, result.gone, entries[self.path("lib/b.flac")][2:]),
                             ([], {}, [a.path, -1, music.MERGED]), options)
        self.assertEqual(audio(os.path.join(self.root, a.path)), audio(self.path("lib/a.flac")))
        os.unlink(self.path("lib/b.flac"))
        self.assertEqual(sync(entries).gone, {})
        # when the one that stayed is gone, there is nothing to stand for it
        music.remove(self.root, [a.path])
        self.assertEqual(self.put("lib/a.flac").added, [a.path])

    def test_merging_with_a_temporary_one(self):
        song(self.path("a.flac"), title="Song", artist="Band", album="Album")
        song(self.path("b.flac"), title="Song (Live)", artist="Band", album="Album", tone=880)
        self.put("a.flac")
        self.put("b.flac", temporary=True)
        self.assertEqual(music.merge(self.root, "Music/Band/Album/Song.flac", "Temporary/Band/Album/Song (Live).flac",
                                     self.songs()), "Music/Band/Album/Song (Live).flac")
        self.assertEqual((self.files(), self.lists()), (["Band/Album/Song (Live).flac"], {}))

    def test_wipe(self):
        song(self.path("a.flac"), picture(), title="A", artist="Band", album="Album")
        self.put("a.flac")
        write(self.root, "Other/x.mp3")
        write(self.root, "Notes/keep.txt")
        write(self.root, "Playlists/old.m3u", "/Other/x.mp3\n")
        write(self.root, "Playlists/keep.txt")
        self.assertEqual(len(music.wipe(self.root, [s.path for s in self.songs()])), 2)
        left = sorted(os.path.relpath(os.path.join(d, n), self.root) for d, _, names in os.walk(self.root) for n in names)
        self.assertEqual(left, [".rockbox/config.cfg", ".rockbox/rockbox.ipod", "Notes/keep.txt", "Playlists/keep.txt"])

    def test_choices_file(self):
        self.assertEqual(Choices.load(self.root), Choices())
        choices = Choices()
        choices.keep_both(["曲", "A", "B", 1], ["曲 (Live)", "A", "B", 2])
        choices.leave_out([["x", "", "", 0]])
        save(self.root, choices.dump())
        self.assertEqual(Choices.load(self.root), choices)
        write(self.root, FILE, json.dumps({"apart": 5}))
        self.assertEqual(Choices.load(self.root), Choices())


class Playlists(Case):
    SONGS = ["Music/A/One.flac", "Music/A/Twö.flac", "Music/B/Three.flac"]

    def read(self):
        return {p.name: (p.songs, p.missing) for p in playlists.read(self.root, self.SONGS)}

    def test_reading(self):
        write(self.root, "Playlists/a.m3u8", "\ufeff#EXTM3U\r\n#EXTINF:1,x\r\n/<HDD0>/Music/A/One.flac\r\n\\music\\a\\TWÖ.flac\r\n/gone.mp3\r\n")
        write(self.root, "Playlists/b.M3U", "../Music/A/Twö.flac\n".encode("cp1252"))
        write(self.root, "Playlists/._a.m3u8")
        write(self.root, "Playlists/notes.txt")
        self.assertEqual(self.read(), {"a": (self.SONGS[:2], 1), "b": ([self.SONGS[1]], 0)})

    def test_writing(self):
        file = playlists.save(self.root, "Mix", self.SONGS)
        self.assertEqual(read(os.path.join(self.root, "Playlists/Mix.m3u8")).decode(),
                         "/Music/A/One.flac\n/Music/A/Twö.flac\n/Music/B/Three.flac\n")
        self.assertEqual(playlists.save(self.root, "New", self.SONGS[:1], file), "Playlists/New.m3u8")
        self.assertEqual(playlists.save(self.root, "NEW", self.SONGS[:1], "Playlists/New.m3u8"), "Playlists/NEW.m3u8")
        self.assertEqual(self.read(), {"NEW": (self.SONGS[:1], 0)})
        write(self.root, "Playlists/old.m3u", "/Music/A/One.flac\n")
        playlists.save(self.root, "old", self.SONGS, "Playlists/old.m3u")
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "Playlists"))), ["NEW.m3u8", "old.m3u8"])
        playlists.delete(self.root, ["Playlists/NEW.m3u8", ".rockbox/config.cfg", "Playlists/../.rockbox/config.cfg"])
        self.assertEqual(list(self.read()), ["old"])
        self.assertTrue(os.path.exists(os.path.join(self.root, ".rockbox/config.cfg")))

    def test_another_folder(self):
        write(self.root, "Lists/a.m3u8", "/Music/A/One.flac\n")
        write(self.root, ".rockbox/config.cfg", "playlist catalog directory: /Lists\n")
        self.assertEqual(list(self.read()), ["a"])
        write(self.root, ".rockbox/config.cfg", "playlist catalog directory: /Gone\n")
        self.assertEqual(playlists.folder(self.root), "Playlists")

    def test_changed(self):
        playlists.save(self.root, "a", [self.SONGS[0], self.SONGS[1], self.SONGS[0]])
        playlists.save(self.root, "b", [self.SONGS[2]])
        before = os.stat(os.path.join(self.root, "Playlists/b.m3u8")).st_ino
        playlists.changed(self.root, {"music/a/one.FLAC": "Music/B/Three.flac", "Music/A/Twö.flac": None})
        self.assertEqual(self.read()["a"][0], ["Music/B/Three.flac"] * 2)
        self.assertEqual(os.stat(os.path.join(self.root, "Playlists/b.m3u8")).st_ino, before)


if __name__ == "__main__":
    unittest.main()
