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
