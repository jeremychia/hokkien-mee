"""Characterization test for location-candidate extraction.

Pins down what extract_location_candidates() returns today for a frozen
sample of posts, so refactors can prove they did not change behaviour.

Regenerate the golden file deliberately with:
    UPDATE_GOLDEN=1 python3 -m unittest tests.test_location_candidates
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "extractor"))

import locations  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "posts_sample.json")
GOLDEN = os.path.join(HERE, "fixtures", "candidates_golden.json")


class LocationCandidatesGolden(unittest.TestCase):
    def test_candidates_match_golden(self):
        with open(FIXTURE, encoding="utf-8") as f:
            posts = json.load(f)
        actual = [locations.extract_location_candidates(p) for p in posts]

        if os.environ.get("UPDATE_GOLDEN"):
            with open(GOLDEN, "w", encoding="utf-8") as f:
                json.dump(actual, f, ensure_ascii=False, indent=0)
            self.skipTest("golden file regenerated")

        with open(GOLDEN, encoding="utf-8") as f:
            expected = json.load(f)
        self.assertEqual(len(actual), len(expected))
        for i, (a, e) in enumerate(zip(actual, expected)):
            self.assertEqual(a, e, f"post #{i} changed: {posts[i]['text'][:60]!r}")


if __name__ == "__main__":
    unittest.main()
