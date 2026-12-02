import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from posts import (  # noqa: E402
    make_post_key,
    parse_post,
    parse_reaction_count,
    parse_relative_age,
)


class RelativeAge(unittest.TestCase):
    def test_short_and_long_forms_agree(self):
        self.assertEqual(parse_relative_age("4d"), (timedelta(days=4), "day"))
        self.assertEqual(parse_relative_age("4 days ago"), (timedelta(days=4), "day"))
        self.assertEqual(parse_relative_age("2w"), (timedelta(weeks=2), "week"))
        self.assertEqual(parse_relative_age("54m"), (timedelta(minutes=54), "minute"))

    def test_article_forms_mean_one(self):
        self.assertEqual(parse_relative_age("a week ago"), (timedelta(weeks=1), "week"))
        self.assertEqual(parse_relative_age("a day ago"), (timedelta(days=1), "day"))
        self.assertEqual(
            parse_relative_age("about an hour ago"), (timedelta(hours=1), "hour")
        )

    def test_unparseable_is_none_not_an_exception(self):
        self.assertIsNone(parse_relative_age(""))
        self.assertIsNone(parse_relative_age("yesterday-ish"))


class ReactionCount(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(parse_reaction_count("1 reaction; see who reacted to this"), 1)
        self.assertEqual(parse_reaction_count("8 reactions; see who reacted to this"), 8)

    def test_empty_is_zero(self):
        self.assertEqual(parse_reaction_count(""), 0)

    def test_own_reaction_button_is_unknown(self):
        self.assertIsNone(parse_reaction_count("Change Like reaction"))


class PostKey(unittest.TestCase):
    def test_uses_facebook_id_when_present(self):
        self.assertEqual(make_post_key({"post_id": "123", "text": "x"}), "123")

    def test_hashes_when_missing_and_is_deterministic(self):
        raw = {"post_id": "", "author": "A", "text": "Any reviews?"}
        self.assertEqual(make_post_key(raw), make_post_key(dict(raw)))
        self.assertTrue(make_post_key(raw).startswith("h_"))

    def test_different_posts_get_different_keys(self):
        a = make_post_key({"post_id": "", "author": "A", "text": "one"})
        b = make_post_key({"post_id": "", "author": "A", "text": "two"})
        self.assertNotEqual(a, b)


class ParsePost(unittest.TestCase):
    RAW = {
        "post_id": "9",
        "author": "A",
        "timestamp": "2w",
        "extracted_at": "2026-02-18T10:00:00.000Z",
        "text": "hi",
        "location": "Some Place",
        "images": ["u"],
        "reactions": "3 reactions; see who reacted to this",
        "comments": [{"author": "B", "text": "ok"}],
        "post_link": "L",
    }

    def test_created_at_is_anchored_to_the_posts_own_scrape_time(self):
        p = parse_post(self.RAW)
        self.assertEqual(
            p.created_at, datetime(2026, 2, 4, 10, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(p.created_precision, "week")

    def test_fields(self):
        p = parse_post(self.RAW)
        self.assertEqual(p.reaction_count, 3)
        self.assertEqual(p.checkin, "Some Place")
        self.assertEqual(p.comments[0].text, "ok")

    def test_accepts_plus_offset_timestamps_too(self):
        raw = dict(self.RAW, extracted_at="2026-12-02T14:04:40.907228+00:00")
        self.assertEqual(parse_post(raw).extracted_at.year, 2026)


if __name__ == "__main__":
    unittest.main()
