"""Provenance: every candidate records which part of the post it came from."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from locations import (  # noqa: E402
    EXPLICIT,
    INFERRED,
    SOURCE_CHECKIN,
    SOURCE_COMMENT,
    SOURCE_GUESS,
    SOURCE_TEXT,
    extract_candidate_tiers,
    extract_candidates,
    extract_location_candidates,
)
from tests.helpers import load_fixture_posts, make_post  # noqa: E402


def by_text(cands):
    return {c.text: c for c in cands}


class Sources(unittest.TestCase):
    def test_each_kind_of_origin_is_labelled(self):
        post = make_post(
            "Shiok HKM was great, 844 Tampines St 82",
            location="Golden Mile Food Centre",
            comments=["It is at Blk 152 Serangoon North Ave 2"],
        )
        got = by_text(extract_candidates(post))
        self.assertEqual((got["844 Tampines St 82"].source, got["844 Tampines St 82"].tier), (SOURCE_TEXT, EXPLICIT))
        self.assertEqual((got["Golden Mile Food Centre"].source, got["Golden Mile Food Centre"].tier), (SOURCE_CHECKIN, EXPLICIT))
        self.assertEqual((got["152 Serangoon North Ave 2"].source, got["152 Serangoon North Ave 2"].tier), (SOURCE_COMMENT, EXPLICIT))
        self.assertEqual((got["Shiok Hokkien Mee"].source, got["Shiok Hokkien Mee"].tier), (SOURCE_GUESS, INFERRED))

    def test_a_name_found_in_two_places_keeps_its_first_and_highest_origin(self):
        # the check-in repeats a name the post text already stated: text wins
        post = make_post("Lunch at Golden Mile Food Centre", location="Golden Mile Food Centre")
        golden = [c for c in extract_candidates(post) if c.text == "Golden Mile Food Centre"]
        self.assertEqual(len(golden), 1)  # not listed twice
        self.assertEqual(golden[0].source, SOURCE_TEXT)  # the first origin wins, not the check-in

    def test_a_post_with_nothing_locatable_has_no_candidates(self):
        self.assertEqual(extract_candidates(make_post("Yummy")), [])


class StillTheSameStrings(unittest.TestCase):
    def test_tiers_and_flat_list_are_views_of_the_richer_result(self):
        for post in load_fixture_posts():
            cands = extract_candidates(post)
            tiers = extract_candidate_tiers(post)
            self.assertEqual(tiers.explicit, [c.text for c in cands if c.tier == EXPLICIT])
            self.assertEqual(tiers.inferred, [c.text for c in cands if c.tier == INFERRED])
            self.assertEqual(extract_location_candidates(post), [c.text for c in cands])

    def test_explicit_always_precedes_inferred(self):
        for post in load_fixture_posts():
            tiers = [c.tier for c in extract_candidates(post)]
            self.assertEqual(tiers, sorted(tiers, key=[EXPLICIT, INFERRED].index))

    def test_comments_only_ever_supply_address_shaped_explicit_candidates(self):
        for post in load_fixture_posts():
            for c in extract_candidates(post):
                if c.source == SOURCE_COMMENT:
                    self.assertEqual(c.tier, EXPLICIT)
                    self.assertTrue(c.text.lstrip()[:1].isdigit(), c.text)


if __name__ == "__main__":
    unittest.main()
