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


class SentenceFragmentsAreNotStalls(unittest.TestCase):
    """Every string below is a real false positive from the scraped data:
    a sentence that merely happens to put a capitalised word before "HKM"."""

    def test_rejects_function_words_and_verbs(self):
        for frag in ("Both", "Having", "Need", "Ordered", "In", "For", "Hello Fellow",
                     "CANNOT MAKE IT", "It's", "Definitely"):
            with self.subTest(frag):
                self.assertEqual(hkm_stall_names(f"{frag} HKM"), [])

    def test_rejects_generic_descriptions(self):
        for frag in ("Best Presentation", "WORST", "Tallest", "Top", "Standard", "Street",
                     "Food Court", "Damn High Standard", "Chinese", "Breakfast", "Consistent",
                     "Michelin", "SG", "AI", "XD", "U", "New"):
            with self.subTest(frag):
                self.assertEqual(hkm_stall_names(f"{frag} HKM"), [])

    def test_strips_leading_chatter_but_keeps_the_stall(self):
        self.assertEqual(hkm_stall_names("Definitely Ah Ong HKM"), ["Ah Ong Hokkien Mee"])
        self.assertEqual(hkm_stall_names("It's Tian Seng HKM"), ["Tian Seng Hokkien Mee"])
        self.assertEqual(hkm_stall_names("Hello Ah Huat HKM"), ["Ah Huat Hokkien Mee"])

    def test_real_stall_names_still_pass(self):
        for stall in ("Shiok", "Chuan", "Ah Jie", "Big Fat Boy", "Jackson", "Feng", "Simon Road",
                      "Hong Heng", "Neighbourwok", "Umami", "Xiaodi", "Herng", "Uncle Peter",
                      "Tian Seng", "Yi Ji", "You Fu", "Ho Ji", "Seah Imm", "Fat Cat",
                      "Fire Monkey", "Double Happiness", "Mdm Zhang", "Rolex Uncle", "FY", "QJ",
                      "Hoe", "Bao Er", "Chang Cheng", "Ah Soon", "Ah Yu", "Hoji", "Youfu", "Xiao Di",
                      "Soon Hock", "Yong Heng", "Satisfried", "Tun Xiang's"):
            with self.subTest(stall):
                self.assertEqual(hkm_stall_names(f"{stall} HKM"), [f"{stall} Hokkien Mee"])


if __name__ == "__main__":
    unittest.main()
