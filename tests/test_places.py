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
