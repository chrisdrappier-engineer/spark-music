import unittest
from fractions import Fraction

from spark_music.kern import duration, parse_kern, pitch

# Piano in two staves (part 1) plus a violin (part 2): pickup of a quarter,
# a chord, a tie across the bar line, a spine split/join in the right hand,
# a grace note, dynamics, minor mode and a 3/4 -> 2/4 change after a barline.
KERN = "\n".join([
    "!!!COM: Elsner, Jozef",
    "!!!CDT: 1769-1854",
    "**kern\t**kern\t**kern\t**dynam",
    "*part1\t*part1\t*part2\t*",
    "*staff2\t*staff1\t*staff3\t*",
    '*\t*\t*I"Violino\t*',
    "*k[b-]\t*k[b-]\t*k[b-]\t*",
    "*d:\t*d:\t*d:\t*",
    "*M3/4\t*M3/4\t*M3/4\t*",
    "*MM90\t*MM90\t*MM90\t*",
    "4r\t4a\t4r\t p",
    "=1\t=1\t=1\t=1",
    "2D 2F 2A\t2dd\t4f\t.",
    ".\t.\t4e\t.",
    "4C#\t4cc#[\t4a\tf",
    "=2\t=2\t=2\t=2",
    "*\t*^\t*\t*",
    "2D\t4cc#]\t8f\t2a\t.",
    ".\t.\t8g\t.\t.",
    ".\t4ee\t4a\t.\t.",
    ".\t8qff\t.\t.\t.",
    "4r\t4ff\t4b-\t4a\t.",
    "*\t*v\t*v\t*\t*",
    "=3\t=3\t=3\t=3",
    "*M2/4\t*M2/4\t*M2/4\t*",
    "4D\t4d\t4d\t.",
    "4A\t4a\t4a\t.",
] + ["=%d\t=%d\t=%d\t=%d\n4D\t4d\t4d\t.\n4A\t4a\t4a\t." % (i, i, i, i) for i in range(4, 6)]
  + ["==\t==\t==\t==", "*-\t*-\t*-\t*-"])


class KernTest(unittest.TestCase):
    def test_tokens(self):
        self.assertEqual(duration("4c"), 12)
        self.assertEqual(duration("8.d"), 9)
        self.assertEqual(duration("12e"), 4)
        self.assertEqual(duration("3%2f"), 32)
        self.assertEqual(duration("0r"), 96)
        self.assertEqual(pitch("c"), 60)
        self.assertEqual(pitch("cc#"), 73)
        self.assertEqual(pitch("C"), 48)
        self.assertEqual(pitch("BB-"), 46)
        self.assertEqual(pitch("4dd]"), 74)

    def test_parse(self):
        s, info = parse_kern(KERN)
        self.assertEqual(len(s.bars), 6)
        self.assertEqual([(b.num, b.den) for b in s.bars[:4]], [(3, 4), (3, 4), (3, 4), (2, 4)])
        self.assertEqual(s.bars[0].key, 2 + 12)  # D minor
        self.assertEqual(s.bars[0].tempo, 90.0)
        self.assertEqual(info["meta"]["COM"], ["Elsner, Jozef"])
        self.assertEqual(info["staves_per_part"], [2, 1])
        self.assertIn("Violino", s.parts[1]["name"])
        pick = [n for n in s.notes if n.bar == 0]
        self.assertEqual([(n.pos, n.pitch) for n in pick], [(24, 69)])  # right-aligned pickup
        tied = [n for n in s.notes if n.pitch == 73 and n.bar == 1]
        self.assertEqual(tied[0].dur, 24)  # quarter + quarter over the bar line
        self.assertEqual([n for n in s.notes if n.pitch == 73 and n.bar == 2], [])
        b1 = sorted((n.pos, n.pitch) for n in s.notes if n.bar == 1)
        self.assertIn((0, 50), b1)
        self.assertIn((24, 73), b1)
        b2 = sorted((n.pos, n.pitch, n.part) for n in s.notes if n.bar == 2)
        self.assertIn((6, 67, 0), b2)   # the split's second voice, still part 1
        self.assertIn((12, 76, 0), b2)
        self.assertEqual(s.dynamics[:2], [(0, 24, 2), (1, 24, 5)])

    def test_grace_and_errors(self):
        from spark_music.score import ScoreError
        s, _ = parse_kern(KERN)
        self.assertEqual([n.pitch for n in s.notes].count(77), 1)  # 4ff only: the grace note 8qff is skipped
        with self.assertRaises(ScoreError):
            parse_kern("**kern\n*M4/4\n=1\n4c\n*-")
        self.assertEqual(duration("q"), None)
        self.assertEqual(Fraction(duration("16")), 3)


if __name__ == "__main__":
    unittest.main()
