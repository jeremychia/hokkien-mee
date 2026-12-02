import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from mentions import (  # noqa: E402
    NO_CANDIDATES,
    RESOLVED,
    UNRESOLVED,
    build_mention,
    read_mentions,
    write_mentions,
)
from places import place_id  # noqa: E402


class BuildMention(unittest.TestCase):
    def test_no_candidates(self):
        m = build_mention("k", [], None)
        self.assertEqual(m.status, NO_CANDIDATES)
        self.assertIsNone(m.place_id)

    def test_candidates_but_no_geocode(self):
        m = build_mention("k", ["somewhere vague"], None)
        self.assertEqual(m.status, UNRESOLVED)
        self.assertEqual(m.candidates, ("somewhere vague",))

    def test_resolved_carries_place_id_matching_places_module(self):
        m = build_mention("k", ["69 Bedok"], (1.3, 103.9, "69 bedok", "69 BEDOK STH AVE 3"))
        self.assertEqual(m.status, RESOLVED)
        self.assertEqual(m.place_id, place_id("69 BEDOK STH AVE 3"))
        self.assertEqual((m.lat, m.lng), (1.3, 103.9))


class Roundtrip(unittest.TestCase):
    def test_write_then_read_is_lossless_and_one_line_per_mention(self):
        ms = [
            build_mention("a", [], None),
            build_mention("b", ["x"], (1.0, 2.0, "x", "ADDR")),
        ]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.jsonl")
            write_mentions(path, ms)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(len(f.readlines()), 2)
            self.assertEqual(list(read_mentions(path)), ms)


if __name__ == "__main__":
    unittest.main()


class CanonicalPlaces(unittest.TestCase):
    def test_two_spellings_at_one_coordinate_share_a_place_id(self):
        from mentions import with_canonical_places

        a = build_mention("a", ["x"], (1.0, 2.0, "x", "ADDR HOUGANG"))
        b = build_mention("b", ["y"], (1.0, 2.0, "y", "ADDR BUANGKOK"))
        out = with_canonical_places([a, b])
        self.assertEqual(out[0].place_id, out[1].place_id)
        self.assertEqual(out[0].address, "ADDR BUANGKOK")

    def test_unresolved_mentions_pass_through_untouched(self):
        from mentions import with_canonical_places

        u = build_mention("u", ["x"], None)
        self.assertEqual(with_canonical_places([u]), [u])
