"""Tests for the piano-model pipeline: MusicXML reader, tokens, checks, generation."""

import tempfile
import unittest
from pathlib import Path

import numpy as np

from spark_music.analysis import bar_grams, bars_from_tokens, stats
from spark_music.score import parse_mxl, texture
from spark_music.tokens import Vocab, era_of, transpose

# Two staves, 3/4, G major, pickup bar, a tie across the bar line and a chord.
XML = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1"><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
<part id="P1">
 <measure number="0" implicit="yes">
  <attributes><divisions>2</divisions><key><fifths>1</fifths><mode>major</mode></key>
   <time><beats>3</beats><beat-type>4</beat-type></time><staves>2</staves></attributes>
  <direction><direction-type><dynamics><p/></dynamics></direction-type><sound tempo="90"/></direction>
  <note><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><staff>1</staff></note>
 </measure>
 <measure number="1">
  <note><pitch><step>G</step><octave>5</octave></pitch><duration>4</duration><staff>1</staff></note>
  <note><pitch><step>B</step><octave>5</octave></pitch><duration>2</duration><staff>1</staff><tie type="start"/></note>
  <backup><duration>6</duration></backup>
  <note><pitch><step>G</step><octave>3</octave></pitch><duration>6</duration><staff>2</staff></note>
  <note><chord/><pitch><step>D</step><octave>4</octave></pitch><duration>6</duration><staff>2</staff></note>
 </measure>
 <measure number="2">
  <note><pitch><step>B</step><octave>5</octave></pitch><duration>2</duration><staff>1</staff><tie type="stop"/></note>
  <note><pitch><step>A</step><alter>0</alter><octave>5</octave></pitch><duration>4</duration><staff>1</staff></note>
  <backup><duration>6</duration></backup>
  <note><pitch><step>F</step><alter>1</alter><octave>3</octave></pitch><duration>6</duration><staff>2</staff></note>
 </measure>
</part></score-partwise>"""


class TestScore(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.path = str(Path(self.d.name) / "t.xml")
        Path(self.path).write_text(XML)

    def tearDown(self):
        self.d.cleanup()

    def test_parse(self):
        s = parse_mxl(self.path, min_bars=1)
        self.assertEqual(len(s.bars), 3)
        self.assertEqual((s.bars[0].num, s.bars[0].den, s.bars[0].key, s.bars[0].tempo), (3, 4, 7, 90.0))
        first = s.notes[0]
        self.assertEqual((first.bar, first.pos, first.pitch), (0, 24, 74))  # pickup right-aligned on beat 3
        tied = [n for n in s.notes if n.pitch == 83]
        self.assertEqual(len(tied), 1)
        self.assertEqual(tied[0].dur, 24)  # quarter + quarter across the bar line
        self.assertEqual(s.dynamics, [(0, 24, 2)])
        self.assertEqual(texture(s)["staves"], 2)

    def test_tokens_roundtrip(self):
        s = parse_mxl(self.path, min_bars=1)
        v = Vocab(["Test_Composer"])
        body, bars = v.encode(s)
        self.assertEqual([v.itos[body[i]] for i in bars], ["BAR"] * 3)
        self.assertEqual(v.itos[body[-1]], "EOS")
        piece = v.decode(body)
        got = sorted((round(n["start"], 3), n["pitch"], round(n["len"], 3)) for n in piece["notes"])
        want = sorted((round(n.bar * 3 + n.pos / 12, 3), n.pitch, round(n.dur / 12, 3)) for n in s.notes)
        self.assertEqual(got, want)
        self.assertEqual(piece["total_beats"], 9.0)

    def test_transpose(self):
        s = parse_mxl(self.path, min_bars=1)
        v = Vocab([])
        body = np.array(v.encode(s)[0])
        up = transpose(body, 3, v)
        self.assertIn(v["KEY_10"], up)          # G major -> Bb major
        self.assertIn(v["PITCH_77"], up)        # D5 -> F5
        self.assertEqual(len(up), len(body))
        self.assertTrue((transpose(up, -3, v) == body).all())

    def test_composer_tokens_do_not_shift_body_ids(self):
        s = parse_mxl(self.path, min_bars=1)
        self.assertEqual(Vocab([]).encode(s)[0], Vocab(["A", "B", "C"]).encode(s)[0])

    def test_era(self):
        self.assertEqual(era_of("safe", 1750), "baroque")   # Bach
        self.assertEqual(era_of("safe", 1600), "renaissance")
        self.assertEqual(era_of("safe", 1791), "classical")
        self.assertEqual(era_of("safe", 1849), "romantic")
        self.assertEqual(era_of("safe", "1918"), "modern")
        self.assertEqual(era_of("trad", ""), "folk")
        self.assertIsNone(era_of("safe", ""))


class TestChecks(unittest.TestCase):
    def test_bar_grams_transposition_invariant(self):
        rng = np.random.default_rng(0)
        bars = [[(int(p), int(q)) for p, q in zip(rng.integers(0, 48, 4), rng.integers(50, 70, 4))]
                for _ in range(12)]
        up = [[(p, q + 5) for p, q in b] for b in bars]
        self.assertTrue(bar_grams(bars, 8))
        self.assertEqual(bar_grams(bars, 8), bar_grams(up, 8))
        other = [[(p, q + (i % 2)) for p, q in b] for i, b in enumerate(bars)]
        self.assertFalse(bar_grams(bars, 8) & bar_grams(other, 8))

    def test_stats(self):
        bars = [[(0, 60), (0, 64), (0, 67), (24, 72)], [(0, 62), (12, 65)], [], [(0, 60), (0, 64), (0, 67), (24, 72)]]
        s = stats(bars)
        self.assertEqual(s["best_key"], "C major")
        self.assertEqual(s["scale_consistency"], 1.0)
        self.assertEqual(s["empty_bars"], 0.25)
        self.assertAlmostEqual(s["repetition"], 1 / 3, places=3)


class TestGenerate(unittest.TestCase):
    def test_untrained_model_obeys_grammar(self):
        import torch
        from spark_music.generate import generate
        from spark_music.model import Config, MusicLM
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        if dev == "cpu":
            self.skipTest("generation uses CUDA autocast")
        v = Vocab(["X"])
        torch.manual_seed(0)
        model = MusicLM(Config(vocab=len(v), ctx=256, d=64, layers=2, heads=2)).to(dev).eval()
        body = generate(model, v, "romantic", "X", seconds=20, seed=1, device=dev)
        kinds = [v.kind(t) for t in body]
        self.assertEqual(kinds[0], "BAR")
        for a, b in zip(kinds, kinds[1:]):
            if a == "PITCH":
                self.assertEqual(b, "DUR")
        self.assertNotIn("BOS", kinds)
        self.assertNotIn("COMP", kinds)
        bars = bars_from_tokens(body, v)
        for b in bars:
            pos = [p for p, _ in b]
            self.assertEqual(pos, sorted(pos))


class LoopingModel:
    """Stands in for a model that wants to write the same bar forever:
    BAR POS_0 PITCH_60 DUR_12 POS_12 PITCH_64 DUR_12 BAR ..., with the
    preferred token far likelier than the rest but not certain."""

    def __init__(self, v, device):
        import torch
        from types import SimpleNamespace
        self.c = SimpleNamespace(ctx=512)
        self.v, self.dev = v, device
        nxt = {"BAR": "POS_0", "POS_0": "PITCH_60", "PITCH_60": "DUR_12", "POS_12": "PITCH_64",
               "PITCH_64": "DUR_12"}
        self.table = torch.zeros(len(v), len(v))
        for a, b in nxt.items():
            self.table[v[a], v[b]] = 9.0
        self.table[v["COMP_X"], v["BAR"]] = 9.0
        self.table[v["DUR_12"], v["POS_12"]] = 6.0
        self.table[v["DUR_12"], v["BAR"]] = 6.0

    def __call__(self, x):
        return self.table[x[0, -1].item()].to(self.dev)[None, None, :].expand(1, x.shape[1], -1)


class TestLoopGuard(unittest.TestCase):
    def test_third_identical_bar_is_refused(self):
        from spark_music.generate import LoopGuard
        g = LoopGuard()
        for s in (1, 2, 3, 4, 5, 5):
            self.assertTrue(g.allows(s))
            g.add(s)
        self.assertFalse(g.allows(5))
        self.assertTrue(g.allows(6))

    def test_near_repeats_are_rationed_but_distant_returns_allowed(self):
        from spark_music.generate import LoopGuard
        g = LoopGuard()
        for s in range(1, 21):
            g.add(s)
        self.assertTrue(g.allows(1))        # a theme coming back 20 bars later
        g = LoopGuard()
        for s in (1, 2, 1, 2):               # an A B A B vamp, inside the 4-bar grace
            self.assertTrue(g.allows(s))
            g.add(s)
        self.assertFalse(g.allows(1))       # a third near repeat in 5 bars is too many

    def test_guard_breaks_a_model_that_loops(self):
        import torch
        from spark_music.analysis import bars_from_tokens
        from spark_music.generate import generate
        if not torch.cuda.is_available():
            self.skipTest("generation uses CUDA autocast")
        v = Vocab(["X"])
        model = LoopingModel(v, "cuda")

        def longest_run(body):
            sigs = [tuple(sorted(b)) for b in bars_from_tokens(body, v)]
            best = run = 1
            for x, y in zip(sigs, sigs[1:]):
                run = run + 1 if x == y and x else 1
                best = max(best, run)
            return best

        raw = generate(model, v, "romantic", "X", seconds=40, seed=3, device="cuda", loop_guard=False)
        info = {}
        guarded = generate(model, v, "romantic", "X", seconds=40, seed=3, device="cuda", info=info)
        self.assertGreaterEqual(longest_run(raw), 4)
        self.assertLessEqual(longest_run(guarded), 2 + 1)  # at most one bar kept after max_retries
        self.assertGreater(info["rejected_bars"], 0)


if __name__ == "__main__":
    unittest.main()
