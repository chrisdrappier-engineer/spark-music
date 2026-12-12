import json
import tempfile
import unittest
from pathlib import Path

from spark_music.listening_check import Checks, cut, report
from spark_music.taste import TasteLog


def piece():
    notes = [{"start": b * 4.0 + q, "len": 1.0, "pitch": 60 + b, "bar": b, "dyn": 4, "inst": "piano"}
             for b in range(4) for q in range(4)]
    notes.append({"start": 6.0, "len": 8.0, "pitch": 40, "bar": 1, "dyn": 4, "inst": "piano"})  # held past the cut
    return {"notes": notes, "bars": [{"beat": b * 4.0, "len": 4.0} for b in range(4)],
            "tempos": [(0.0, 90.0), (8.0, 120.0)], "dynamics": [], "total_beats": 16.0, "lineup": ["piano"]}


class Cut(unittest.TestCase):
    def test_slice(self):
        c = cut(piece(), 1, 3)
        self.assertEqual(c["total_beats"], 8.0)
        self.assertEqual(min(n["start"] for n in c["notes"]), 0.0)
        self.assertEqual({n["bar"] for n in c["notes"]}, {0, 1})
        held = next(n for n in c["notes"] if n["pitch"] == 40)
        self.assertEqual(held["len"], 6.0)                      # clipped at the excerpt's end
        self.assertEqual(c["tempos"], [(0.0, 90.0), (4.0, 120.0)])


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        d = root / "renders/_check/t1"
        d.mkdir(parents=True)
        items = [{"id": "q001", "kind": "role", "truth": "stops", "label": "full_cadence", "files": ["q001.wav"],
                  "source": []},
                 {"id": "q002", "kind": "pair", "descriptor": "act", "truth": "B", "levels": [0, 3],
                  "files": ["q002a.wav", "q002b.wav"], "source": []}]
        (d / "items.json").write_text(json.dumps({"set": "t1", "items": items}))
        self.checks = Checks(root / "renders", TasteLog(root / "taste"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_view_hides_labels(self):
        v = self.checks.view()
        self.assertEqual(v["set"], "t1")
        flat = json.dumps(v["items"])
        self.assertNotIn("full_cadence", flat)
        self.assertNotIn("truth", flat)
        self.assertEqual(v["items"][1]["clips"], ["/files/_check/t1/q002a.wav", "/files/_check/t1/q002b.wav"])

    def test_answers_and_report(self):
        with self.assertRaises(ValueError):
            self.checks.answer({"set": "t1", "item": "q001", "answer": "A"}, "sess1")
        r = self.checks.answer({"set": "t1", "item": "q001", "answer": "stops"}, "sess1")
        self.assertIsNone(r["report"])
        r = self.checks.answer({"set": "t1", "item": "q002", "answer": "A"}, "sess1")
        self.assertEqual(r["report"]["role_agreement"], 1.0)
        self.assertEqual(r["report"]["pairs"], {"act": {"disagree": 1}})
        # changing an answer: the latest counts
        r = self.checks.answer({"set": "t1", "item": "q002", "answer": "B"}, "sess1")
        self.assertEqual(r["report"]["pairs"], {"act": {"agree": 1}})

    def test_skips_dont_count(self):
        self.assertEqual(report([{"id": "q1", "kind": "role", "truth": "stops"}], {"q1": "skip"})["role_agreement"], None)

    def test_bad_set_name(self):
        with self.assertRaises(ValueError):
            self.checks.view("../x")


if __name__ == "__main__":
    unittest.main()


class Levels(unittest.TestCase):
    def test_tail_doesnt_boost_and_peaks_are_limited(self):
        import numpy as np

        from spark_music.piano import level
        from spark_music.synth import SR
        t = np.arange(3 * SR) / SR
        tone = 0.3 * np.sin(2 * np.pi * 220 * t)
        sig = np.concatenate([tone, np.zeros(9 * SR)])          # 3 s of music, 9 s of silence
        out = level(np.stack([sig, sig], axis=1))
        body = out[:3 * SR, 0]
        rms_db = 20 * np.log10(np.sqrt(np.mean(body ** 2)))
        self.assertAlmostEqual(rms_db, -20.0, delta=1.0)        # the music, not the silence, sets the level
        loud = level(np.stack([sig * 3, sig * 3], axis=1), target_db=-3)
        self.assertLessEqual(np.abs(loud).max(), 0.891)         # never past -1 dBFS
