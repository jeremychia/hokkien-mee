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


class Provenance(unittest.TestCase):
    RESULT = (1.0, 2.0, "844 tampines st 82", "844 TAMPINES ST 82")

    def test_a_resolved_mention_records_where_its_matched_query_came_from(self):
        m = build_mention("k", ["844 tampines st 82", "Shiok Hokkien Mee"], self.RESULT,
                          sources={"844 tampines st 82": "comment", "Shiok Hokkien Mee": "guess"})
        self.assertEqual(m.source, "comment")

    def test_source_is_none_when_not_given_or_unknown_or_not_resolved(self):
        self.assertIsNone(build_mention("k", ["x"], self.RESULT).source)
        self.assertIsNone(build_mention("k", ["x"], self.RESULT, sources={"other": "text"}).source)
        self.assertIsNone(build_mention("k", ["x"], None, sources={"x": "text"}).source)
        self.assertIsNone(build_mention("k", [], None, sources={}).source)

    def test_source_survives_a_write_read_roundtrip(self):
        ms = [build_mention("k", ["844 tampines st 82"], self.RESULT, sources={"844 tampines st 82": "text"})]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.jsonl")
            write_mentions(path, ms)
            self.assertEqual(list(read_mentions(path)), ms)

    def test_files_written_before_the_field_existed_still_load(self):
        old = ('{"address": "A", "candidates": ["x"], "lat": 1.0, "lng": 2.0, "matched_query": "x",'
               ' "place_id": "p", "post_key": "k", "status": "resolved"}\n')
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                f.write(old)
            (m,) = list(read_mentions(path))
        self.assertIsNone(m.source)
        self.assertEqual(m.matched_query, "x")

    def test_counting_resolved_mentions_by_source(self):
        from mentions import count_by_source

        r = self.RESULT
        ms = [
            build_mention("a", ["q"], r),  # no provenance recorded
            build_mention("b", ["844 tampines st 82"], r, sources={"844 tampines st 82": "comment"}),
            build_mention("c", ["844 tampines st 82"], r, sources={"844 tampines st 82": "comment"}),
            build_mention("d", ["x"], None),  # not resolved: not counted
        ]
        self.assertEqual(dict(count_by_source(ms)), {"comment": 2, "unknown": 1})


if __name__ == "__main__":
    unittest.main()
