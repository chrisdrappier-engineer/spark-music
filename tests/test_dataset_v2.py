"""Tests for the v2 dataset pieces: ensemble scores, style tags, mode labels, name matching."""

import sys
import tempfile
import unittest
from pathlib import Path

from spark_music.analysis import LogReg, label_modes
from spark_music.score import parse_mxl
from spark_music.tokens import ERAS_V1, Vocab, era_of

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import filter_pdmx  # noqa: E402

# A clarinet in B-flat (written a tone above sounding, key D = sounding C) and
# a flute doubling its first note.
ENSEMBLE = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="3.1"><part-list>
 <score-part id="P1"><part-name>Clarinet</part-name></score-part>
 <score-part id="P2"><part-name>Flute</part-name></score-part></part-list>
<part id="P1"><measure number="1">
  <attributes><divisions>1</divisions><key><fifths>2</fifths></key><time><beats>2</beats><beat-type>4</beat-type></time>
   <transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
  <note><pitch><step>D</step><octave>5</octave></pitch><duration>1</duration></note>
  <note><pitch><step>E</step><octave>5</octave></pitch><duration>1</duration></note>
</measure></part>
<part id="P2"><measure number="1">
  <attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>2</beats><beat-type>4</beat-type></time></attributes>
  <note><pitch><step>C</step><octave>5</octave></pitch><duration>1</duration></note>
  <note><pitch><step>G</step><octave>5</octave></pitch><duration>1</duration></note>
</measure></part></score-partwise>"""


class TestEnsemble(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.path = str(Path(self.d.name) / "e.xml")
        Path(self.path).write_text(ENSEMBLE)

    def tearDown(self):
        self.d.cleanup()

    def test_transposing_part_sounds_at_concert_pitch(self):
        s = parse_mxl(self.path, min_bars=1)
        self.assertEqual(sorted(n.pitch for n in s.notes if n.staff == 0), [72, 74])  # C5, D5
        self.assertEqual(s.bars[0].key, 0)  # written D major = sounding C major

    def test_doubled_notes_merge(self):
        v = Vocab([])
        body, _ = v.encode(parse_mxl(self.path, min_bars=1))
        pitches = [v.itos[t] for t in body if v.kind(t) == "PITCH"]
        self.assertEqual(pitches.count("PITCH_72"), 1)
        self.assertEqual(len(pitches), 3)


class TestVocab(unittest.TestCase):
    def test_style_in_prefix(self):
        v = Vocab(["X"])
        self.assertEqual([v.itos[t] for t in v.prefix("romantic", "X", "hymn")],
                         ["BOS", "ERA_romantic", "STYLE_hymn", "COMP_X"])
        self.assertEqual(v.itos[v.prefix("romantic", None)[2]], "STYLE_keyboard")

    def test_first_model_vocab_still_loads(self):
        old = Vocab(["X"], ERAS_V1, [])
        d = {"composers": ["X"], "itos": old.itos}  # saved before eras/styles were recorded
        v = Vocab.from_json(d)
        self.assertEqual(v.itos, old.itos)
        self.assertEqual([v.itos[t] for t in v.prefix("folk", None, "hymn")], ["BOS", "ERA_folk", "COMP_other"])

    def test_renaissance(self):
        self.assertEqual(era_of("safe", 1594), "renaissance")  # Lassus
        self.assertEqual(era_of("safe", 1750), "baroque")


class TestModes(unittest.TestCase):
    def test_a_minor_under_c_signature(self):
        v = Vocab([])
        T = lambda *s: [v[x] for x in s]  # noqa: E731
        bar = lambda *ps: T("BAR", "POS_0", *[y for p in ps for y in (f"PITCH_{p}", "DUR_12")])  # noqa: E731
        body = (T("BAR", "TS_4/4", "KEY_0", "TEMPO_96", "POS_0", "PITCH_45", "DUR_12", "PITCH_69", "DUR_12")
                + bar(44, 68) + bar(45, 72) + T("EOS"))  # A ... G# ... A
        out, n = label_modes(body, v)
        self.assertEqual(n, 1)
        self.assertIn(v["KEY_21"], out)  # A minor
        major = (T("BAR", "TS_4/4", "KEY_0", "TEMPO_96", "POS_0", "PITCH_48", "DUR_12", "PITCH_72", "DUR_12")
                 + bar(43, 71) + bar(48, 72) + T("EOS"))
        self.assertEqual(label_modes(major, v)[1], 0)


class TestNames(unittest.TestCase):
    def setUp(self):
        self.c = filter_pdmx.Composers([
            {"id": "Q1", "born": 1866, "died": 1930, "links": 3, "names": ["Joseph Lincoln Hall"]},
            {"id": "Q2", "born": 1856, "died": 1932, "links": 5, "names": ["Charles Hutchinson Gabriel"]},
            {"id": "Q3", "born": 1820, "died": 1890, "links": 2, "names": ["Robert Hall"]},
        ])

    def test_partial_given_names(self):
        self.assertEqual(self.c.lookup("J. Lincoln Hall")[0], {"Q1"})
        self.assertEqual(self.c.lookup("Chas. H. Gabriel")[0], {"Q2"})
        self.assertEqual(self.c.lookup("Rev. J. L. Hall")[0], {"Q1"})

    def test_first_given_name_must_match(self):
        self.assertEqual(self.c.lookup("Lincoln Hall")[0], set())
        self.assertEqual(filter_pdmx.classify("Chas. H. Gabriel", self.c)[0], "eu_only")


class TestLogReg(unittest.TestCase):
    def test_separates(self):
        X = [[0, 1], [0.2, 1.1], [3, 0], [3.2, 0.1]]
        p = LogReg().fit(X, [0, 0, 1, 1]).prob(X)
        self.assertTrue((p[:2] < 0.5).all() and (p[2:] > 0.5).all())


if __name__ == "__main__":
    unittest.main()
