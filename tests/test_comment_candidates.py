"""Rule C: a comment may add a location candidate only if it is address-shaped
(starts with a digit: a block/street address or postal code), never a bare
name or phrase.

Measured on 71 real comment-only pins: address-shaped ones were right ~55% of
the time, names and phrases ~22% ("Wow at a food court nearby" pinned a
Tampines post to Toa Payoh). Posts keep every kind of candidate; only
comments are held to the stricter standard.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from locations import extract_candidate_tiers, extract_location_candidates  # noqa: E402
from tests.helpers import make_post  # noqa: E402


class CommentsMayOnlySupplyAddresses(unittest.TestCase):
    def test_a_street_address_in_a_comment_still_counts(self):
        got = extract_location_candidates(make_post("Great HKM", comments=["It is at Blk 152 Serangoon North Ave 2"]))
        self.assertIn("152 Serangoon North Ave 2", got)

    def test_a_postal_code_in_a_comment_still_counts(self):
        got = extract_location_candidates(make_post("Great HKM", comments=["Ah Huat FHKM at 308C Punggol Walk, Singapore 823308"]))
        self.assertIn("823308", got)

    def test_a_place_name_in_a_comment_is_ignored(self):
        for comment in ("I think beauty world", "Is ds one at Golden Mile hawker center ??",
                        "Wow at a food court nearby, I might try it out",
                        "Mayflower hawker centre is not very clean"):
            with self.subTest(comment):
                self.assertEqual(extract_location_candidates(make_post("Great HKM", comments=[comment])), [])

    def test_a_known_stall_name_in_a_comment_is_ignored(self):
        # "Ah Ong" is a curated stall, but a commenter naming it is often recommending it
        got = extract_location_candidates(make_post("Great HKM", comments=["Check out Ah Ong Hokkien Mee, so good"]))
        self.assertEqual(got, [])

    def test_the_same_name_in_the_post_itself_still_counts(self):
        got = extract_location_candidates(make_post("Great HKM at Golden Mile Food Centre"))
        self.assertTrue(any("Golden Mile" in c for c in got), got)

    def test_a_curated_override_that_resolves_to_a_postal_code_counts(self):
        # Ah Jie is overridden to 560721, so a commenter naming it yields an address-shaped candidate
        got = extract_location_candidates(make_post("Great HKM", comments=["Should try Ah Jie Hokkien Mee nearby"]))
        self.assertIn("560721", got)

    def test_an_ignored_comment_name_does_not_block_the_same_name_in_the_post(self):
        # the rejected comment candidate must not claim the name's slot
        post = make_post("Chuan HKM today", comments=["Chuan Hokkien Mee is good"])
        alone = make_post("Chuan HKM today")
        self.assertEqual(extract_candidate_tiers(post), extract_candidate_tiers(alone))

    def test_post_candidates_keep_their_order_and_come_before_comment_addresses(self):
        post = make_post("Lunch at Golden Mile Food Centre", comments=["Blk 152 Serangoon North Ave 2"])
        got = extract_location_candidates(post)
        self.assertLess(got.index(next(c for c in got if "Golden Mile" in c)), got.index("152 Serangoon North Ave 2"))


if __name__ == "__main__":
    unittest.main()
