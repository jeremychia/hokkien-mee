import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from places import place_id  # noqa: E402


class PlaceId(unittest.TestCase):
    def test_is_case_insensitive(self):
        self.assertEqual(place_id("69 Bedok South Avenue 3"), place_id("69 BEDOK SOUTH AVENUE 3"))

    def test_is_eight_hex_chars(self):
        pid = place_id("anything")
        self.assertEqual(len(pid), 8)
        int(pid, 16)

    def test_value_is_pinned(self):
        # IDs may already be in saved links / the front-end; changing the
        # formula would silently orphan them, so pin one known value.
        self.assertEqual(place_id("a"), "ca978112")


class SamePlace(unittest.TestCase):
    A = (1.3300000, 103.8500000, "210 LORONG 8 TOA PAYOH SINGAPORE 310210")
    B = (1.3300500, 103.8500500, "210 LORONG 8 TOA PAYOH MARKET & HAWKER CENTRE")
    C = (1.3600000, 103.9000000, "UNRELATED ROAD SINGAPORE 123456")

    def moves(self, groups, points=None):
        from places import same_place_moves
        return same_place_moves(points or [self.A, self.B, self.C], groups)

    def test_other_pins_move_onto_the_first_address(self):
        from places import coord_key
        moves, missing = self.moves([{"addresses": [self.A[2], self.B[2]]}])
        self.assertEqual(moves, {coord_key(self.B[0], self.B[1]): self.A})
        self.assertEqual(missing, [])

    def test_addresses_match_case_insensitively_and_the_target_never_moves(self):
        moves, _ = self.moves([{"addresses": [self.A[2].lower(), self.B[2].upper()]}])
        self.assertEqual(len(moves), 1)
        self.assertNotIn(self.A[:2], [tuple(map(float, k.split(","))) for k in moves])

    def test_an_address_nobody_resolved_to_is_reported_not_ignored(self):
        moves, missing = self.moves([{"addresses": [self.A[2], "NO SUCH PLACE"]}])
        self.assertEqual(moves, {})
        self.assertEqual(missing, ["NO SUCH PLACE"])

    def test_a_missing_target_skips_the_whole_group(self):
        moves, missing = self.moves([{"addresses": ["NO SUCH PLACE", self.B[2]]}])
        self.assertEqual(moves, {})
        self.assertEqual(missing, ["NO SUCH PLACE"])

    def test_places_in_no_group_are_untouched(self):
        moves, _ = self.moves([{"addresses": [self.A[2], self.B[2]]}])
        from places import coord_key
        self.assertNotIn(coord_key(self.C[0], self.C[1]), moves)


class CanonicalAddresses(unittest.TestCase):
    A = (1.3654781, 103.8813571, "Kang Choo Bin Walk, Kovan, Hougang")
    B = (1.3654781, 103.8813571, "Kang Choo Bin Walk, Kovan, Buangkok")

    def test_same_coordinates_share_one_address_regardless_of_order(self):
        from places import canonical_addresses, coord_key

        forward = canonical_addresses([self.A, self.B])
        backward = canonical_addresses([self.B, self.A])
        self.assertEqual(forward, backward)
        self.assertEqual(len(forward), 1)
        self.assertEqual(
            forward[coord_key(self.A[0], self.A[1])],
            "Kang Choo Bin Walk, Kovan, Buangkok",
        )

    def test_distinct_coordinates_stay_distinct(self):
        from places import canonical_addresses

        out = canonical_addresses([(1.0, 103.0, "X"), (1.1, 103.0, "Y")])
        self.assertEqual(sorted(out.values()), ["X", "Y"])


class PostOverrides(unittest.TestCase):
    """One post can be pinned to a place, or kept off the map."""

    NEWTON = (1.3100, 103.8400, "500 CLEMENCEAU AVENUE NORTH NEWTON FOOD CENTRE SINGAPORE 229495")
    EDGEDALE = (1.4000, 103.9000, "660A EDGEDALE PLAINS WATERWAY SUNDEW SINGAPORE 821660")

    def setUp(self):
        from tests.helpers import make_post
        self.review = make_post("a review of 660A", post_id="1")
        self.other = make_post("Hokkien Mee Club at Newton", post_id="2")
        self.edgedale = make_post("Block 660A Edgedale Plains", post_id="3")
        self.announce = make_post("a map of hokkien mee", post_id="4")
        self.posts = [self.review, self.other, self.edgedale, self.announce]

    def geocoded(self, *pairs):
        return [{"post": p, "lat": at[0], "lng": at[1], "query": "q", "address": at[2]} for p, at in pairs]

    def mentions(self, *pairs):
        from mentions import build_mention
        return [build_mention(p.key, ["x"], (at[0], at[1], "q", at[2])) for p, at in pairs]

    def run_overrides(self, pins, drop, pairs=None):
        from places import apply_post_overrides
        pairs = pairs or [(self.review, self.NEWTON), (self.other, self.NEWTON), (self.edgedale, self.EDGEDALE),
                          (self.announce, self.NEWTON)]
        return apply_post_overrides(self.geocoded(*pairs), self.mentions(*pairs), self.posts, pins, drop)

    def test_a_pinned_post_moves_to_the_named_place(self):
        geo, ments, problems = self.run_overrides([{"post": "1", "address": "660A Edgedale"}], [])
        self.assertEqual(problems, [])
        moved = [g for g in geo if g["post"].key == "1"][0]
        self.assertEqual((moved["lat"], moved["lng"], moved["address"]), self.EDGEDALE)
        self.assertEqual([g["address"] for g in geo if g["post"].key == "2"], [self.NEWTON[2]])
        m = [m for m in ments if m.post_key == "1"][0]
        self.assertEqual((m.status, m.address, m.source), ("resolved", self.EDGEDALE[2], "override"))

    def test_an_excluded_post_leaves_the_map_and_is_recorded_as_excluded(self):
        geo, ments, problems = self.run_overrides([], [{"post": "4"}])
        self.assertEqual(problems, [])
        self.assertEqual(sorted(g["post"].key for g in geo), ["1", "2", "3"])
        m = [m for m in ments if m.post_key == "4"][0]
        self.assertEqual((m.status, m.address, m.place_id), ("excluded", None, None))

    def test_a_post_that_geocoded_nowhere_can_still_be_pinned(self):
        pairs = [(self.other, self.NEWTON), (self.edgedale, self.EDGEDALE)]
        geo, ments, problems = self.run_overrides([{"post": "1", "address": "660A Edgedale"}], [], pairs)
        self.assertEqual(problems, [])
        self.assertEqual(sorted(g["post"].key for g in geo), ["1", "2", "3"])

    def test_an_address_that_matches_no_place_is_reported(self):
        geo, ments, problems = self.run_overrides([{"post": "1", "address": "999 NOWHERE"}], [])
        self.assertEqual(len(problems), 1)
        self.assertEqual([g["address"] for g in geo if g["post"].key == "1"], [self.NEWTON[2]])  # unchanged

    def test_an_address_that_matches_two_places_is_reported(self):
        geo, ments, problems = self.run_overrides([{"post": "1", "address": "SINGAPORE"}], [])
        self.assertEqual(len(problems), 1)

    def test_an_override_for_a_missing_post_is_reported(self):
        geo, ments, problems = self.run_overrides([], [{"post": "nope"}])
        self.assertEqual(problems, ["excluded_posts: no post 'nope'"])

    def test_a_pinned_post_does_not_count_as_the_place_it_is_pinned_to(self):
        pairs = [(self.review, self.EDGEDALE), (self.other, self.NEWTON)]
        geo, ments, problems = self.run_overrides([{"post": "1", "address": "660A Edgedale"}], [], pairs)
        self.assertEqual(len(problems), 1)  # nothing else resolved there, so there is no place to pin to


class PostNamesOverride(unittest.TestCase):
    def test_a_pin_with_a_query_goes_to_the_geocoded_place_even_when_no_post_resolved_there(self):
        from places import apply_post_overrides
        from tests.helpers import make_post
        post = make_post("moved")
        g = [{"post": post, "lat": 1.0, "lng": 103.0, "query": "q", "address": "OLD"}]
        out, _, problems = apply_post_overrides(
            g, [], [post], [{"post": post.key, "query": "680302", "note": "n"}], [],
            geocode=lambda q: (1.5, 103.7, "NEW " + q))
        self.assertEqual((out[0]["address"], problems), ("NEW 680302", []))
        _, _, problems = apply_post_overrides(
            g, [], [post], [{"post": post.key, "query": "x", "note": "n"}], [], geocode=lambda q: None)
        self.assertEqual(len(problems), 1)

    def test_the_shipped_overrides_name_real_posts_and_are_well_formed(self):
        from places import load_post_overrides
        pins, drop = load_post_overrides()
        for e in pins + drop:
            self.assertTrue(e["post"].isdigit() and e.get("note"), e)
        for e in pins:
            self.assertTrue(e.get("address") or e.get("query"), e)  # an existing place, or one to geocode
