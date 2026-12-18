import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import omr_to_pieces as op  # noqa: E402
from build_dataset_v4 import leaks, natural_name  # noqa: E402
from spark_music.score import parse_mxl  # noqa: E402

SONG = ["Songs", "For voice, piano", "For voices with keyboard"]


def note(step, octave, dur, staff=1):
    return (f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch><duration>{dur}</duration>"
            f"<staff>{staff}</staff></note>")


def page(bars, time=(4, 4), grand=True, final=False):
    """One homr-like page: a piano part (or one staff), one whole-bar note per staff and bar."""
    ms = ""
    for i in range(bars):
        at = (f"<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>{time[0]}</beats>"
              f"<beat-type>{time[1]}</beat-type></time>" + ("<staves>2</staves>" if grand else "") + "</attributes>"
              ) if i == 0 else ""
        end = "<barline><bar-style>heavy-heavy</bar-style></barline>" if final and i == bars - 1 else ""
        low = f"<backup><duration>3</duration></backup>{note('C', 3, 3, 2)}" if grand else ""
        ms += f"<measure>{at}{note('E', 5, 3)}{low}{end}</measure>"
    f = Path(tempfile.mkdtemp()) / "p-1.musicxml"
    f.write_text(f'<score-partwise><part-list/><part id="P1">{ms}</part></score-partwise>')
    p = op.load_page(f)
    return p


class Instruments(unittest.TestCase):
    def check(self, sig, subjects, want, desc="Complete Score"):
        self.assertEqual(op.page_classes(sig, subjects, desc), want)

    def test_keyboard(self):
        self.check((2,), ["For piano"], ["piano"] * 2)
        self.check((2, 1), ["For organ"], ["organ"] * 3)
        self.check((1, 2), ["For piano"], None)

    def test_four_hands_needs_both_players_on_the_page(self):
        self.check((2,), ["For piano 4 hands"], None)
        self.check((2, 2), ["For piano 4 hands"], ["piano"] * 4)
        self.check((2,), ["For orchestra"], None, "For Piano 4 hands (composer)")

    def test_voices(self):
        self.check((1, 2), SONG, ["voice", "piano", "piano"])
        self.check((2,), SONG, ["piano"] * 2)
        self.check((1, 1, 1, 1), ["For mixed chorus", "For unaccompanied chorus"], op.SATB)
        self.check((1, 1, 1, 1), ["For male chorus", "For unaccompanied chorus"], ["voice"] * 4)

    def test_chamber(self):
        self.check((1, 1, 1, 1), ["For 2 violins, viola, cello"], ["violin", "violin", "viola", "cello"])
        self.check((1, 1, 2), ["For violin, cello, piano"], ["violin", "cello", "piano", "piano"])
        self.check((2,), ["For violin, piano"], None)  # the violin staff is missing
        self.check((1, 2), ["For clarinet, piano"], None)  # written transposed
        self.check((1, 1), ["For violin, continuo"], ["violin", "cello"])

    def test_orchestra(self):
        self.check((2,), ["For orchestra"], ["piano"] * 2)
        self.check((1, 1, 1, 2, 1, 1), ["For orchestra"], None)
        self.check((1, 2), ["For violin, orchestra", "For orchestra with soloists"], ["violin", "piano", "piano"])
        self.check((2, 2), ["For piano, orchestra", "For orchestra with soloists"], ["piano"] * 4)


class Pages(unittest.TestCase):
    def test_metre_is_carried_over_when_it_fits_better(self):
        p = page(4, time=(4, 4))
        self.assertEqual(p["fill"], [F(3)] * 4)
        op.carry_metre(p, (3, 4))
        self.assertEqual(p["metre"], [(3, 4)] * 4)
        q = page(4, time=(3, 4))
        op.carry_metre(q, (4, 4))
        self.assertEqual(q["metre"], [(3, 4)] * 4)

    def test_pages_join_and_split_at_final_bar(self):
        a, b = page(16, (3, 4), final=True), page(20, (3, 4))
        for p in (a, b):
            p["keys"] = op.part_keys(["piano", "piano"])
        pieces = op.movements(op.join([a, b]))
        self.assertEqual([len(next(iter(x.values()))) for x in pieces], [16, 20])
        path = Path(tempfile.mkdtemp()) / "x.mxl"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("score.musicxml", op.to_xml(pieces[1]))
        s = parse_mxl(str(path))
        self.assertEqual((len(s.bars), s.bars[0].num, len(s.notes), s.irregular), (20, 3, 40, 0))
        self.assertEqual({n.pitch for n in s.notes}, {76, 48})

    def test_a_part_missing_from_a_page_is_silent(self):
        song, intro = page(8, (3, 4)), page(8, (3, 4))
        solo = page(8, (3, 4), grand=False)
        song["staves"] = solo["staves"] + song["staves"]
        song["keys"] = op.part_keys(["voice", "piano", "piano"])
        intro["keys"] = op.part_keys(["piano", "piano"])
        j = op.join([intro, song])["parts"]
        self.assertEqual({k: len(v) for k, v in j.items()}, {("piano", 0): 16, ("piano", 1): 16, ("voice", 0): 16})
        self.assertEqual(sum(len(m.findall("note")) for m in j[("voice", 0)]), 8)

    def test_guitar_sounds_an_octave_lower(self):
        s = page(1, grand=False)["staves"][0]
        op.shift_octave(s, "guitar")
        self.assertEqual(s[0].findtext("note/pitch/octave"), "4")
        self.assertIsInstance(s[0], ET.Element)


class Build(unittest.TestCase):
    def test_validation_leak(self):
        self.assertTrue(leaks([1], [], {1}, set()))
        self.assertFalse(leaks([2], [5], {1}, {5}))
        self.assertTrue(leaks([2], [5, 6], {1}, {5, 6}))

    def test_names(self):
        self.assertEqual(natural_name("Kleffel, Arno"), "Arno Kleffel")


if __name__ == "__main__":
    unittest.main()
