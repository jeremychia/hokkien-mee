import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from locations import _OVERRIDES, extract_location_candidates  # noqa: E402
from tests.helpers import make_post  # noqa: E402

AH_JIE_POSTAL = "560721"  # Blk 721 Ang Mo Kio Ave 8, #01-2811


class AhJieOverride(unittest.TestCase):
    """One verified address covers every way the group spells this stall."""

    def test_every_spelling_resolves_to_the_one_postal_code(self):
        for text in ("AhJie Hokkien Mee was great", "Ah Jie HKM again", "AMK Ah Jie HKM",
                     "ahjie hokkien mee queue"):
            with self.subTest(text):
                self.assertIn(AH_JIE_POSTAL, extract_location_candidates(make_post(text)))

    def test_overrides_use_the_postal_code_so_the_venue_filter_accepts_the_result(self):
        # A query starting with a digit skips the food-keyword check, and a
        # block address has no food keyword in it ("721 ANG MO KIO AVENUE 8").
        merges = _OVERRIDES["merges"]
        for name in ("AhJie Hokkien Mee", "Ah Jie Hokkien Mee", "ahjie hokkien mee",
                     "AMK Ah Jie Hokkien Mee"):
            with self.subTest(name):
                self.assertEqual(merges[name], AH_JIE_POSTAL)
                self.assertTrue(merges[name][0].isdigit())

    def test_other_stalls_are_not_swept_up(self):
        got = extract_location_candidates(make_post("Ah Huat HKM was good"))
        self.assertNotIn(AH_JIE_POSTAL, got)


if __name__ == "__main__":
    unittest.main()
