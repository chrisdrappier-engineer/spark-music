import importlib.util
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT)]
_spec = importlib.util.spec_from_file_location("build_dataset_v3", ROOT / "tools/build_dataset_v3.py")
b3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(b3)


class ComposerLabel(unittest.TestCase):
    def test_full_name_beats_initials_and_inverted(self):
        self.assertEqual(b3.composer_label(Counter({"Czerny, C.": 26, "Carl Czerny": 8,
                                                    "Carl Czerny1791 - 1857": 2})), "Carl_Czerny")
        self.assertEqual(b3.composer_label(Counter({"Mrs. C. H. Morris": 122, "Lelia Morris": 1})), "Lelia_Morris")

    def test_dates_and_titles_removed(self):
        self.assertEqual(b3.composer_label(Counter({"Wilhelm Brockhaus 1819-1888": 13})), "Wilhelm_Brockhaus")
        self.assertEqual(b3.composer_label(Counter({"Rev. Elisha A. Hoffman": 31})), "Elisha_A_Hoffman")

    def test_letters_without_decomposition(self):
        self.assertEqual(b3.composer_label(Counter({"Stanisław Moniuszko": 3})), "Stanislaw_Moniuszko")
        self.assertEqual(b3.composer_label(Counter({"Antonín Dvořák": 18, "A.Dvorak": 2})), "Antonin_Dvorak")

    def test_text_writers(self):
        self.assertIn("Q257456", b3.TEXT_WRITERS)  # Fanny Crosby


if __name__ == "__main__":
    unittest.main()
