import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import read_books as R  # noqa: E402


class TextTest(unittest.TestCase):
    def test_normalise(self):
        self.assertEqual(R.tokens("Aehnlichkeit"), R.tokens("Ähnlichkeit"))
        self.assertEqual(R.tokens("dieſes Huͤlfsmittel"), R.tokens("dieses Hülfsmittel"))
        self.assertEqual(R.tokens("Ru⸗\nhepuncte"), ["Ruhepuncte"])
        self.assertEqual(R.tokens("§. 80. Die"), ["80", "Die"])

    def test_wer(self):
        self.assertEqual(R.wer(["a", "b", "c"], ["a", "b", "c"]), 0)
        self.assertAlmostEqual(R.wer(["a", "b", "c"], ["a", "x", "c"]), 1 / 3)
        self.assertAlmostEqual(R.wer(["a", "b"], []), 1)


class ClassifyTest(unittest.TestCase):
    vocab = Counter({"Demohngeachtet": 4, "enthalten": 9, "diese": 50, "Demnach": 5, "noch": 30})

    def kinds(self, ocr, new):
        return [c["kind"] for c in R.classify(ocr.split(), new.split(), self.vocab)]

    def test_swapped_real_word_is_flagged(self):
        self.assertEqual(self.kinds("Demohngeachtet enthalten diese", "Demnach enthalten diese"), ["changed"])

    def test_garbage_replaced_is_a_fix(self):
        self.assertEqual(self.kinds("Gegenſtaͤnde xq ee enthalten", "Gegenstände viele enthalten"), ["fixed"])

    def test_lost_line_filled(self):
        self.assertEqual(self.kinds("diese", "diese neue Zeile"), ["filled"])

    def test_dropped_real_words_flagged(self):
        self.assertEqual(self.kinds("enthalten noch diese", "enthalten diese"), ["dropped"])
        self.assertEqual(self.kinds("enthalten ee diese", "enthalten diese"), ["fixed"])

    def test_resplit_is_a_fix(self):
        self.vocab["Aus"] = 5
        self.assertEqual(self.kinds("Aus fuehrung", "Ausfuehrung"), ["fixed"])

    def test_long_s_misread_as_f_is_a_fix(self):
        self.vocab.update({"fie": 40, "feiner": 9})
        self.assertEqual(self.kinds("fie enthalten", "sie enthalten"), ["fixed"])
        self.assertEqual(self.kinds("feiner diese", "seiner diese"), ["fixed"])

    def test_garbled_line_with_one_real_word(self):
        # Only the real word that vanished is reported.
        self.vocab["besondern"] = 6
        c = R.classify("besondern Einthei f lung".split(), "besonderen Eintheilung".split(), self.vocab)
        self.assertEqual([(x["kind"], x["lost"]) for x in c], [("changed", ["besondern"])])


class MergeTest(unittest.TestCase):
    def test_term_key(self):
        self.assertEqual(R.term_key("Half-Cadences"), R.term_key("half cadence"))
        self.assertEqual(R.term_key("The Antecedent Phrase"), R.term_key("antecedent phrases"))
        self.assertNotEqual(R.term_key("bass"), R.term_key("ba"))


if __name__ == "__main__":
    unittest.main()
