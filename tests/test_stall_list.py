"""The plain stall list shipped in the page for readers that don't run scripts."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

import json  # noqa: E402

from site_builder import stall_list_html, structured_data_json  # noqa: E402

META = {"geocoded_count": 1026, "generated_at": "2026-12-04T09:15:33+00:00"}


def place(**fields):
    return {"id": "020fb497", "address": "80 CIRCUIT ROAD CIRCUIT ROAD MARKET AND FOOD CENTRE SINGAPORE 370080",
            "postal": "370080", "lat": 1.3278, "lng": 103.8871, "stalls": [], "sentiment": {"score": None},
            "post_count": 1, **fields}


class StallListTest(unittest.TestCase):
    def test_named_stall_links_to_its_map_pin_and_gives_a_readable_address(self):
        html = stall_list_html([place(stalls=[{"name": "Chuan <Fried>"}])], META, "https://group")
        self.assertIn('<a href="?id=020fb497">Chuan &lt;Fried&gt;</a>', html)
        self.assertIn("80 Circuit Road Market And Food Centre, Singapore 370080", html)

    def test_price_rating_and_press_carry_their_dates_and_sources(self):
        html = stall_list_html([place(
            price={"from": 6.0, "to": 9.0, "date": "2026-10-21", "date_precision": "week", "source": "storefront"},
            sentiment={"score": 4.5, "rated_comments": 103},
            press=[{"url": "https://a", "title": "About it", "source_name": "Seth Lui", "date": "2025-07-25", "focus": True},
                   {"url": "https://b", "title": "Roundup", "source_name": "Eatbook", "date": "", "focus": False}],
        )], META, "https://group")
        self.assertIn("Price: $6–$9 (c. Oct 2026, from a price board photo).", html)
        self.assertIn("Rating: 4.5 out of 5 from 103 member comments.", html)
        self.assertIn('Press: <a href="https://a">About it</a> (Seth Lui, Jul 2025)', html)
        self.assertIn('Also mentioned in: <a href="https://b">Roundup</a> (Eatbook)', html)

    def test_summary_counts_places_and_gives_the_update_date(self):
        html = stall_list_html([place(), place(id="b")], META, "https://group")
        self.assertIn("This map lists 2 places", html)
        self.assertIn("Updated 4 Dec 2026.", html)


class StructuredDataTest(unittest.TestCase):
    def test_closed_and_moved_places_are_left_out_of_the_restaurant_list(self):
        data = json.loads(structured_data_json([
            place(id="open", notice={"status": "moving", "text": "Moving soon"}),
            place(id="gone", notice={"status": "closed", "text": "Closed"}),
            place(id="moved", notice={"status": "moved", "text": "Moved"}),
        ]))
        self.assertEqual([i["item"]["url"] for i in data["itemListElement"]],
                         ["https://jeremychia.github.io/hokkien-mee/?id=open"])

    def test_a_name_cannot_close_the_script_tag_it_sits_in(self):
        self.assertNotIn("</script>", structured_data_json([place(stalls=[{"name": "</script>"}])]))


if __name__ == "__main__":
    unittest.main()
