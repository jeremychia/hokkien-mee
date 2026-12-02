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
