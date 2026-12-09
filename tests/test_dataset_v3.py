import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from build_dataset_v3 import active_parts, family, kern_headers, single_instrument  # noqa: E402
from scan_mutopia import partial_steps, PARTIAL, pickup_rule  # noqa: E402
from spark_music.score import Bar, Note, Score  # noqa: E402


class CatalogueInstruments(unittest.TestCase):
    def test_single_instrument(self):
        self.assertEqual(single_instrument("Piano"), "piano")
        self.assertEqual(single_instrument("Harpsichord, Piano"), "piano")
        self.assertEqual(single_instrument("Harpsichord"), "harpsichord")
        self.assertEqual(single_instrument("Organ"), "organ")
        self.assertEqual(single_instrument("Classical Guitar"), "guitar")
        self.assertIsNone(single_instrument("Voice and Piano"))
        self.assertIsNone(single_instrument("Voice, Orchestra"))
        self.assertIsNone(single_instrument(None))

    def test_family(self):
        self.assertEqual(family(["piano"]), "solo keyboard")
        self.assertEqual(family(["soprano", "alto", "tenor", "bass"]), "choir / voices")
        self.assertEqual(family(["piano", "voice"]), "voice(s) + keyboard")
        self.assertEqual(family(["violin", "viola", "cello"]), "strings")
        self.assertEqual(family(["flute", "oboe", "clarinet", "bassoon", "horn"]), "winds / brass")
        self.assertEqual(family(["violin", "viola", "cello", "contrabass", "flute", "oboe", "horn", "timpani"]),
                         "orchestra")
        self.assertEqual(family(["piano", "violin"]), "mixed chamber")


class Mutopia(unittest.TestCase):
    def test_partial(self):
        vals = [partial_steps(m) for m in PARTIAL.finditer(r"\partial 4 \partial 8. \partial 8*3 \partial 2*3/4")]
        self.assertEqual(vals, [12, 9, 18, 18])

    def test_pickup_rule(self):
        self.assertEqual(pickup_rule(r"\relative c' { c4 d e f }", True), (0, "no \\partial"))
        self.assertEqual(pickup_rule(r"\partial 4 c4 | d1", True)[0], 12)
        self.assertIsNone(pickup_rule(r"\partial 4 c4 | d1", False)[0])           # several MIDI files
        self.assertIsNone(pickup_rule(r"\partial 4 c4 \partial 8 d8", True)[0])  # two different pickups
        self.assertIsNone(pickup_rule(r"\cadenzaOn c4 d e", True)[0])            # free time


class Helpers(unittest.TestCase):
    def test_kern_headers_read_trailing_records(self):
        h = kern_headers("!!!COM: Elsner, Jozef\n**kern\n4c\n*-\n!!!YEM: License CC-BY-4.0\n")
        self.assertEqual(h["COM"], ["Elsner, Jozef"])
        self.assertEqual(h["YEM"], ["License CC-BY-4.0"])

    def test_active_parts(self):
        bars = [Bar(4, 4, 0, 100.0, 48) for _ in range(10)]
        notes = [Note(b, 0, 60, 12, 0, 0) for b in range(10)] + [Note(0, 0, 48, 12, 1, 1)]
        s = Score(bars, notes, [], 2, 0, [{"name": "a", "program": None}, {"name": "b", "program": None}])
        self.assertEqual(active_parts(s, 0.2), 1)  # part b plays in 1 bar of 10
        s.notes += [Note(b, 0, 48, 12, 1, 1) for b in range(1, 4)]
        self.assertEqual(active_parts(s, 0.2), 2)


if __name__ == "__main__":
    unittest.main()
