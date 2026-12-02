import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from locations import hkm_stall_names  # noqa: E402
from tests.helpers import make_post  # noqa: E402


class HkmStallNames(unittest.TestCase):
    def test_expands_the_abbreviation_into_the_canonical_name_shape(self):
        self.assertEqual(hkm_stall_names("Big Fat Boy HKM today"), ["Big Fat Boy Hokkien Mee"])

    def test_strips_leading_filler_words(self):
        self.assertEqual(hkm_stall_names("This Shiok HKM was great"), ["Shiok Hokkien Mee"])

    def test_generic_phrases_are_not_stall_names(self):
        for text in ("The HKM was good", "Best HKM ever", "My HKM", "Delicious HKM", "Wet HKM", "Fried HKM"):
            self.assertEqual(hkm_stall_names(text), [], text)

    def test_does_not_glue_a_name_on_the_previous_line(self):
        # the scraper leaks the logged-in user's name onto its own line
        self.assertEqual(hkm_stall_names("Jeremy\nShiok HKM"), ["Shiok Hokkien Mee"])

    def test_lowercase_prefix_is_not_a_name(self):
        self.assertEqual(hkm_stall_names("had some hkm yesterday"), [])

    def test_dedupes_within_a_text(self):
        self.assertEqual(hkm_stall_names("Ah Jie HKM! love Ah Jie HKM"), ["Ah Jie Hokkien Mee"])

    def test_wired_into_candidate_extraction(self):
        from locations import extract_location_candidates

        post = make_post("Big Fat Boy HKM again")
        self.assertIn("Big Fat Boy Hokkien Mee", extract_location_candidates(post))


if __name__ == "__main__":
    unittest.main()
