import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from locations import make_name_finder  # noqa: E402


class KnownNames(unittest.TestCase):
    NAMES = ["Rainbow Rice House", "Golden Mile", "Newton", "12345", "AB"]

    def setUp(self):
        self.find = make_name_finder(self.NAMES)

    def test_matches_case_insensitively_but_returns_the_canonical_spelling(self):
        # apply_location_overrides looks keys up case-sensitively, so the
        # finder must hand back the key, not the text as the author typed it.
        self.assertEqual(self.find("went to rainbow RICE house today"), ["Rainbow Rice House"])

    def test_respects_word_boundaries(self):
        self.assertEqual(self.find("Newtonian physics"), [])
        self.assertEqual(self.find("near Newton."), ["Newton"])

    def test_ignores_too_short_or_numeric_names(self):
        self.assertEqual(self.find("AB 12345"), [])

    def test_returns_each_name_once_in_order_of_appearance(self):
        text = "Golden Mile then Rainbow Rice House then golden mile again"
        self.assertEqual(self.find(text), ["Golden Mile", "Rainbow Rice House"])

    def test_empty_name_list_is_fine(self):
        self.assertEqual(make_name_finder([])("anything"), [])


if __name__ == "__main__":
    unittest.main()


class WiredIntoExtraction(unittest.TestCase):
    def _post(self, text):
        return {"text": text, "location": "", "comments": []}

    def test_known_name_in_plain_text_now_yields_its_curated_address(self):
        from locations import extract_location_candidates

        got = extract_location_candidates(self._post("Huat ah, Rainbow Rice House now has aircon"))
        self.assertIn("43 NORTH CANAL ROAD SINGAPORE 059299", got)

    def test_known_name_matching_does_not_override_an_explicit_exclude(self):
        from locations import extract_location_candidates

        # 'Chinatown' is in the excludes list but the lowercase alias
        # 'chinatown' exists; matching known names must not undo the exclude.
        self.assertEqual(extract_location_candidates(self._post("Went to Chinatown today")), [])
