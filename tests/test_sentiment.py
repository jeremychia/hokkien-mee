import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from sentiment import compute_location_sentiment  # noqa: E402
from tests.helpers import make_post  # noqa: E402


class LocationSentiment(unittest.TestCase):
    def test_needs_two_signal_bearing_texts_to_rate(self):
        self.assertIsNone(compute_location_sentiment([make_post("Best hokkien mee")])["score"])
        self.assertIsNone(compute_location_sentiment([])["score"])

    def test_counts_post_text_and_each_comment(self):
        got = compute_location_sentiment([make_post("Best wok hei", comments=["Really good", "ok la"])])
        self.assertEqual(got["rated_comments"], 2)  # post + one comment; "ok la" has no signal
        self.assertGreater(got["positive"], 0)

    def test_all_positive_is_five_stars_all_negative_is_one(self):
        pos = compute_location_sentiment([make_post("Amazing", comments=["Delicious"])])
        neg = compute_location_sentiment([make_post("Terrible", comments=["Worst ever"])])
        self.assertEqual(pos["score"], 5.0)
        self.assertEqual(neg["score"], 1.0)

    def test_even_split_is_three_stars(self):
        got = compute_location_sentiment([make_post("Delicious", comments=["Terrible"])])
        self.assertEqual(got["score"], 3.0)

    def test_leaked_labels_do_not_count_as_opinion(self):
        # parse_post strips the age label and badge, so only real words are scored
        post = make_post("Great", comments=[{"text": "4w Rising contributor Superb"}])
        self.assertEqual(compute_location_sentiment([post])["rated_comments"], 2)


if __name__ == "__main__":
    unittest.main()
