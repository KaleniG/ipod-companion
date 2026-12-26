import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ipod_companion.query import Fields, fold, parse  # noqa: E402


def day(*date):
    return datetime.datetime(*date, 12).timestamp()


SONGS = {
    "hello": Fields("Hello", "Adele", "25", 187, day(2026, 7, 16), "Synced", "FLAC"),
    "allegro": Fields("Symphony", "Orchestra", "All'egro", 245, day(2026, 12, 25), "Uploaded", "MP3"),
    "collar": Fields("She’s My Collar", "Gorillaz feat. Kali Uchis", "Humanz", 210, day(2025, 1, 2), "Temporary", "FLAC"),
    "rezero": Fields("Re:Zero 3:07", "MYTH & ROID", "Redo", 3700, day(2026, 7, 1), "Uploaded", "M4A"),
    "sirènes": Fields("Le Chant Des Sirènes", "Fréro Delavega", 'The "Best"', 59, day(2024, 2, 29), "Other computer synced", "OPUS"),
    "ガ": Fields("ガール", "歌手", "曲", 180, day(2026, 7, 16), "Uploaded", "FLAC"),
}


class Query(unittest.TestCase):
    def check(self, *cases):
        for text, wanted in cases:
            match = parse(text)
            self.assertEqual({n for n, s in SONGS.items() if match(s)}, set(wanted.split()), text)

    def test_words(self):
        self.check(("", " ".join(SONGS)), ("   ", " ".join(SONGS)), ("HELLO", "hello"), ("hello adele", "hello"),
                   ("hello gorillaz", ""), ('"my collar"', "collar"), ('"collar my"', ""), ("collar my", "collar"),
                   ("she's", "collar"), ("she’s", "collar"), ("sirenes", "sirènes"), ("frero", "sirènes"), ("ガ", "ガ"), ("カ", ""),
                   ("re:zero", "rezero"), ("ＦＬＡＣ", "hello collar ガ"), ("-flac", "allegro rezero sirènes"),
                   ("-flac -mp3 -opus", "rezero"), ("3:07", "hello rezero"))

    def test_fields(self):
        self.check(('title:"Hello"', "hello"), ('duration:"3:07"', "hello"), (r'''album:"All\'egro"''', "allegro"),
                   ('album:"All\'egro"', "allegro"), ("Title:hello ARTIST:adele", "hello"), ("artist:hello", ""),
                   ('artist:"kali uchis" type:flac', "collar"), ("format:mp3", "allegro"), ("kind:synced", "hello sirènes"),
                   ("kind:temporary", "collar"), (r'album:"the \"best\""', "sirènes"), ("title:“hello”", "hello"),
                   ("-artist:adele type:flac", "collar ガ"), ('title:"zero 3:07"', "rezero"), ("name:collar", "collar"),
                   # still being typed
                   ("title:", " ".join(SONGS)), ('title:"', " ".join(SONGS)), ('title:"hel', "hello"), ("-", " ".join(SONGS)),
                   ("duration:>", " ".join(SONGS)))

    def test_lengths(self):
        self.check(("duration:3", "hello collar ガ"), ("length:<1:00", "sirènes"), ("duration:>3:30", "allegro rezero"),
                   ("duration:>=3:30", "allegro rezero collar"), ("duration:<=3:07", "hello sirènes ガ"),
                   ("duration:3:00..3:10", "hello ガ"), ("duration:1:01:40", "rezero"), ("duration:4:00..", "allegro rezero"),
                   ("duration:..1:00", "sirènes"), ('duration:>"4"', "rezero"), ("duration:x", ""))

    def test_dates(self):
        self.check(("date:2026-07-16", "hello ガ"), ("date:2026-07", "hello rezero ガ"), ("added:2024", "sirènes"),
                   ("date:16/07/2026", "hello ガ"), ("date:>2026-07", "allegro"), ("date:<2025", "sirènes"),
                   ("date:2025..2026-07-01", "collar rezero"), ("date:>=2026-12-25", "allegro"), ("date:2026-02-31", ""),
                   (f'date:{datetime.date(2026, 7, 16).strftime("%B")}', "hello rezero ガ"), ("date:12/2026", "allegro"))

    def test_fold(self):
        self.assertEqual(fold("  Àé’ “x” "), "ae' \"x\"")


if __name__ == "__main__":
    unittest.main()
