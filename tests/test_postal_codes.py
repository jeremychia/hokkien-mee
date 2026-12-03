"""Only a real Singapore postal code is read as one."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from locations import extract_location_candidates  # noqa: E402
from tests.helpers import make_post  # noqa: E402


def postals(text):
    return [c for c in extract_location_candidates(make_post(text)) if c.isdigit()]


class PostalCodes(unittest.TestCase):
    def test_a_real_code_is_found(self):
        self.assertEqual(postals("Blk 80 Circuit Road, Singapore 370080"), ["370080"])
        self.assertEqual(postals("at 310210 coffeeshop"), ["310210"])

    def test_digits_inside_a_longer_number_are_not_a_code(self):
        # "Bkk Delivery: 0639295615" pinned a Bangkok post to Singapore
        self.assertEqual(postals("Bkk Delivery:\n0639295615"), [])
        self.assertEqual(postals("For orders, can call 88116989."), [])
        self.assertEqual(postals("@[61581281427575:2048:Some Page]"), [])

    def test_a_code_followed_by_another_country_is_not_a_code(self):
        self.assertEqual(postals("67 Nguyen Truong To, Ho Chi Minh 700000, Vietnam"), [])
        self.assertEqual(postals("Johor Bahru 80000, Malaysia"), [])


class CountryCentroid(unittest.TestCase):
    def test_nominatim_answering_just_singapore_is_not_a_place(self):
        from unittest import mock
        import geocoding
        reply = mock.Mock(status_code=200)
        reply.json.return_value = [{"lat": "1.2899175", "lon": "103.8519072",
                                    "display_name": "Singapore"}]
        with mock.patch.object(geocoding.requests, "get", return_value=reply):
            self.assertIsNone(geocoding.nominatim_search("295615 singapore"))
        reply.json.return_value = [{"lat": "1.3", "lon": "103.8",
                                    "display_name": "Newton Food Centre, Newton, Singapore"}]
        with mock.patch.object(geocoding.requests, "get", return_value=reply):
            self.assertEqual(geocoding.nominatim_search("newton")[2], "Newton Food Centre, Newton")


if __name__ == "__main__":
    unittest.main()
