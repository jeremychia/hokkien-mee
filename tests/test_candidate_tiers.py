import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "extractor"))

import locations  # noqa: E402
from locations import extract_candidate_tiers, extract_location_candidates  # noqa: E402


def post(text="", location="", comments=()):
    return {"text": text, "location": location, "comments": [{"text": c} for c in comments]}


class Tiers(unittest.TestCase):
    def test_checkin_is_explicit_and_name_guesses_are_inferred(self):
        t = extract_candidate_tiers(post("Shiok HKM was great", "Golden Mile Food Centre"))
        self.assertIn("Golden Mile Food Centre", t.explicit)
        self.assertEqual(t.inferred, ["Shiok Hokkien Mee"])

    def test_a_name_in_both_tiers_is_kept_only_in_the_explicit_one(self):
        # "Chuan Hokkien Mee" is matched by the stall regex (explicit) and
        # would also be found as a known name (inferred)
        t = extract_candidate_tiers(post("Chuan Hokkien Mee at Circuit Road"))
        both = [c.lower() for c in t.explicit] + [c.lower() for c in t.inferred]
        self.assertEqual(len(both), len(set(both)))

    def test_flat_list_is_explicit_then_inferred(self):
        p = post("Shiok HKM", "Golden Mile Food Centre")
        t = extract_candidate_tiers(p)
        self.assertEqual(extract_location_candidates(p), t.explicit + t.inferred)

    def test_explicit_tier_is_exactly_what_extraction_gave_before_guessing_existed(self):
        # Inferred sources may only ever ADD a second tier; they must not
        # change a single explicit candidate.
        with open(os.path.join(HERE, "fixtures", "posts_sample.json"), encoding="utf-8") as f:
            posts = json.load(f)
        for i, p in enumerate(posts):
            with mock.patch.object(locations, "_name_guesses", lambda text: []):
                without = extract_location_candidates(p)
            self.assertEqual(extract_candidate_tiers(p).explicit, without, f"post #{i}")


if __name__ == "__main__":
    unittest.main()
