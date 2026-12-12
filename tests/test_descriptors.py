import unittest

from spark_music.descriptors import clash, describe_piece, voices_level
from spark_music.labels import GRID, Bar

Q = GRID          # quarter note
BAR = 4 * Q       # a 4/4 bar


def bar(i, notes):
    """notes: (beat offset in quarters, pitch, length in quarters) inside bar i of 4/4."""
    s = i * BAR
    return Bar(s, BAR, 0, 4, [(s + round(o * Q), p, round(d * Q)) for o, p, d in notes])


def one(notes, before=None):
    bars = ([bar(0, before)] if before is not None else []) + [bar(len([before] if before is not None else []), notes)]
    return describe_piece(bars)[-1]


class Activity(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(one([(0, 60, 4)])["act"], 0)                                   # one whole note
        self.assertEqual(one([(b, 60, 1) for b in range(4)])["act"], 1)                 # crotchets
        self.assertEqual(one([(b / 2, 60, 0.5) for b in range(8)])["act"], 2)           # quavers
        self.assertEqual(one([(b / 4, 60, 0.25) for b in range(16)])["act"], 4)         # semiquavers

    def test_chord_counts_once(self):
        self.assertEqual(one([(b, p, 1) for b in range(4) for p in (48, 55, 64)])["act"], 1)


class Voices(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(voices_level(0), 0)
        self.assertEqual(voices_level(0.4), 1)
        self.assertEqual(voices_level(2.2), 2)
        self.assertEqual(voices_level(4.6), 4)
        self.assertEqual(voices_level(7.0), 5)

    def test_held_chord_from_previous_bar(self):
        d = one([], before=[(0, 48, 8), (0, 55, 8), (0, 64, 8)])
        self.assertEqual((d["act"], d["voi"]), (0, 3))

    def test_silence(self):
        d = one([])
        self.assertEqual((d["voi"], d["reg"], d["mot"], d["ten"]), (0, None, None, None))


class Register(unittest.TestCase):
    def test_low_and_high(self):
        self.assertEqual(one([(0, 40, 4)])["reg"], 0)
        self.assertEqual(one([(0, 62, 4)])["reg"], 2)
        self.assertEqual(one([(0, 80, 4)])["reg"], 4)

    def test_weighted_by_duration(self):
        # a long low note and a short high one: low wins
        self.assertEqual(one([(0, 40, 4), (0, 84, 0.25)])["reg"], 0)


class Motion(unittest.TestCase):
    def test_scale_is_smooth(self):
        self.assertEqual(one([(b / 2, p, 0.5) for b, p in enumerate([60, 62, 64, 65, 67, 69, 71, 72])])["mot"], "smooth")

    def test_arpeggio_leaps(self):
        self.assertEqual(one([(b, p, 1) for b, p in enumerate([60, 64, 67, 72])])["mot"], "leaping")

    def test_top_line_only(self):
        # stepwise melody over a leaping bass: smooth
        notes = [(b, p, 1) for b, p in enumerate([72, 71, 69, 67])] + [(b, p, 1) for b, p in enumerate([36, 48, 43, 55])]
        self.assertEqual(one(notes)["mot"], "smooth")

    def test_too_few_moves(self):
        self.assertIsNone(one([(0, 60, 2), (2, 67, 2)])["mot"])


class Tension(unittest.TestCase):
    def test_clash(self):
        self.assertTrue(clash({0, 1}))
        self.assertTrue(clash({0, 6}))
        self.assertTrue(clash({0, 11}))
        self.assertFalse(clash({0, 4, 7}))

    def test_triads_are_none(self):
        self.assertEqual(one([(b, p, 1) for b in range(4) for p in (48, 52, 55)])["ten"], "none")

    def test_dominant_seventh_is_some(self):
        # C major beats 1-3, G7 (B-F tritone) on beat 4
        notes = [(b, p, 1) for b in range(3) for p in (48, 52, 55)] + [(3, p, 1) for p in (43, 47, 50, 53)]
        self.assertEqual(one(notes)["ten"], "some")

    def test_cluster_is_high(self):
        self.assertEqual(one([(b, p, 1) for b in range(4) for p in (60, 61, 62)])["ten"], "high")


if __name__ == "__main__":
    unittest.main()
