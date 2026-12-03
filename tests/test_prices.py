import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

import prices  # noqa: E402
from tests.helpers import make_post  # noqa: E402


def read(*items, confidence="high", as_of=None, board_text=""):
    """A raw model answer: items are (label, amount, quote[, from])."""
    return {
        "prices": [{"label": i[0], "amount": i[1], "quote": i[2], **({"from": i[3]} if len(i) > 3 else {})}
                   for i in items],
        "confidence": confidence, "as_of": as_of, "board_text": board_text,
    }


class PriceTokens(unittest.TestCase):
    def test_forms_worth_reading(self):
        for t in ("$5", "S$5.50", "5 dollars", "5 bucks", "5块", "HKM at $ 6"):
            self.assertTrue(prices.has_price(t), t)

    def test_plain_numbers_are_not_prices(self):
        for t in ("Blk 505", "4 prawns and 3 sotong", "open 7am to 2pm", ""):
            self.assertFalse(prices.has_price(t), t)

    def test_amount_must_be_written_in_the_quote(self):
        self.assertTrue(prices.amount_in("S$4 , S$5 , and S$6", 5.0))
        self.assertTrue(prices.amount_in("$5.50 HKM", 5.5))
        self.assertFalse(prices.amount_in("$4 $5 $6", 7.0))
        self.assertFalse(prices.amount_in("$15 plate", 5.0))  # 5 is not 15


class RaisedCents(unittest.TestCase):
    def test_cents_printed_raised_and_flattened_still_match(self):
        self.assertTrue(prices.amount_in("$550/8/10", 5.5))   # what the model copied off "$5⁵⁰/8/10"
        self.assertTrue(prices.amount_in("$5⁵⁰/8/10", 5.5))   # the raised digits themselves
        self.assertTrue(prices.amount_in("$1050", 10.5))

    def test_only_cents_forms_are_accepted(self):
        self.assertFalse(prices.amount_in("$550/8/10", 5.0))  # not any 5
        self.assertFalse(prices.amount_in("$550/8/10", 55.0))
        self.assertFalse(prices.amount_in("$15", 0.15))

    def test_a_flattened_board_read_is_kept_with_the_right_amount(self):
        r = prices.check_read(read((None, 5.5, "$550/8/10"), (None, 8, "$550/8/10")), None)
        self.assertEqual([p["amount"] for p in r["prices"]], [5.5, 8.0])

    def test_a_new_image_prompt_rereads_photos_only(self):
        a = prices.digest("1_0", "image", "old prompt")
        self.assertNotEqual(a, prices.digest("1_0", "image", "new prompt"))


class CheckRead(unittest.TestCase):
    def test_a_quote_found_in_the_text_is_kept(self):
        r = prices.check_read(read(("small", 6, "small $6")), "Had the small $6 today")
        self.assertEqual(r["prices"], [{"label": "small", "amount": 6.0, "quote": "small $6"}])
        self.assertEqual(r["rejected"], [])

    def test_a_quote_the_model_made_up_is_rejected(self):
        r = prices.check_read(read((None, 6, "it costs $6")), "Had the small $6 today")
        self.assertEqual(r["prices"], [])
        self.assertIn("not found", r["rejected"][0]["why"])

    def test_an_amount_missing_from_its_own_quote_is_rejected(self):
        r = prices.check_read(read((None, 7, "$4 $5 $6")), None)
        self.assertEqual(r["prices"], [])
        self.assertIn("not written", r["rejected"][0]["why"])

    def test_implausible_amounts_are_rejected(self):
        r = prices.check_read(read((None, 0.5, "50c"), (None, 400, "$400"), (None, 5, "$5")), None)
        self.assertEqual([p["amount"] for p in r["prices"]], [5.0])
        self.assertEqual(len(r["rejected"]), 2)

    def test_quotes_survive_curly_apostrophes_and_line_breaks(self):
        text = "Tabao’d from\nUmami $6 + 30c"
        self.assertEqual(len(prices.check_read(read((None, 6, "Tabao'd from Umami $6")), text)["prices"]), 1)

    def test_repeats_are_dropped_and_origin_kept(self):
        r = prices.check_read(read((None, 5, "$5", "Comment 2"), (None, 5, "$5")), None)
        self.assertEqual(len(r["prices"]), 1)
        self.assertEqual(r["prices"][0]["from"], "comment 2")

    def test_photos_are_checked_for_plausibility_but_not_against_text(self):
        r = prices.check_read(read((None, 4, "FRIED HOKKIEN MEE $4 $5 $6")), None)
        self.assertEqual(len(r["prices"]), 1)

    def test_unknown_confidence_counts_as_low(self):
        self.assertEqual(prices.check_read({"prices": [], "confidence": "sure"})["confidence"], "low")

    def test_low_confidence_reads_are_not_usable(self):
        self.assertFalse(prices.usable(prices.check_read(read((None, 5, "$5"), confidence="low"), None)))
        self.assertTrue(prices.usable(prices.check_read(read((None, 5, "$5"), confidence="medium"), None)))
        self.assertFalse(prices.usable(prices.check_read(read(), None)))


class PressExcerpt(unittest.TestCase):
    PATTERNS = [{"text": "ah hock", "needs_dish": True}]

    def test_a_focus_article_is_read_from_the_top(self):
        self.assertTrue(prices.press_excerpt("Intro. " * 5 + "Ah Hock is $4.", self.PATTERNS, True)
                        .startswith("Intro."))

    def test_a_roundup_keeps_only_the_text_around_the_stall(self):
        text = "Stall A sells it for $9. " + "filler " * 400 + "Ah Hock charges $4. " + "more " * 400 + "Stall Z is $12."
        out = prices.press_excerpt(text, self.PATTERNS, False)
        self.assertIn("Ah Hock charges $4", out)
        self.assertNotIn("$9", out)
        self.assertNotIn("$12", out)


class Dating(unittest.TestCase):
    def setUp(self):
        # scraped 2026-02-18 10:00; "4w" old -> 2026-01-21, to the week
        self.post = make_post(
            "Small $5 now", key=None, post_id="111", timestamp="4w",
            post_link="https://fb.test/p/111",
            comments=[{"text": "Now $6!", "timestamp": "2 days ago"}])
        self.names = {self.post.key: [{"name": "Ah Hock Hokkien Mee", "source": "text"}]}

    def _obs(self, raw, job):
        job = {"hash": "h", **job}
        return prices.build_observations(
            {job["id"]: {"hash": "h", **prices.check_read(raw, job.get("text"))}}, [job],
            [self.post], self.names)

    def test_a_post_is_dated_from_when_it_was_scraped(self):
        text = prices.post_text(self.post)
        (o,) = self._obs(read(("small", 5, "Small $5 now", "post")),
                         {"id": "post:111", "source": "post", "post_key": "111", "text": text})
        self.assertEqual((o["date"], o["date_precision"], o["source"]), ("2026-01-21", "week", "post"))
        self.assertEqual(o["url"], "https://fb.test/p/111")

    def test_a_comment_gets_its_own_newer_date(self):
        text = prices.post_text(self.post)
        obs = self._obs(read((None, 5, "Small $5 now", "post"), (None, 6, "Now $6!", "comment 1")),
                        {"id": "post:111", "source": "post", "post_key": "111", "text": text})
        self.assertEqual([(o["source"], o["date"]) for o in obs],
                         [("comment", "2026-02-16"), ("post", "2026-01-21")])  # newest first
        self.assertEqual(obs[0]["id"], "post:111#comment 1")

    def test_press_keeps_its_publication_date(self):
        job = {"id": "press:u|ahhock", "source": "press", "stall_key": "ahhock", "stall": "Ah Hock",
               "url": "https://x.test/a", "title": "T", "source_name": "Eatbook", "date": "2025-06-18",
               "text": "Title: T\n\nAh Hock is S$4."}
        (o,) = self._obs(read((None, 4, "S$4")), job)
        self.assertEqual((o["date"], o["date_precision"], o["stall_key"]), ("2025-06-18", "day", "ahhock"))

    def test_the_photos_own_sign_names_the_stall(self):
        names = {"111": [{"name": "Other Stall Hokkien Mee", "source": "text"},
                         {"name": "Ah Hock Fried Hokkien Noodles", "source": "sign", "image_id": "111_1"}]}
        self.assertEqual(prices.stall_of("111", names, "111_1")["name"], "Ah Hock Fried Hokkien Noodles")
        self.assertEqual(prices.stall_of("111", names)["name"], "Other Stall Hokkien Mee")

    def test_an_address_is_not_a_stall(self):
        self.assertIsNone(prices.stall_of("1", {"1": [{"name": "Blk 68 Geylang Bahru"}]}))

    def test_a_changed_source_is_read_again(self):
        self.assertNotEqual(prices.digest("a"), prices.digest("a more"))
        self.assertEqual(prices.digest("a"), prices.digest("a"))
        jobs = [{"id": "post:1", "hash": "new"}]
        calls = []

        class Fake:
            def text(self, prompt):
                calls.append(prompt)
                return read()

        job = {"id": "post:1", "hash": "new", "source": "post", "prompt": "p", "text": "t"}
        prices.run_jobs([job], {"post:1": {"hash": "old"}}, Fake(), log=lambda *_: None)
        prices.run_jobs([job], {"post:1": {"hash": "new"}}, Fake(), log=lambda *_: None)
        self.assertEqual(len(calls), 1)
        del jobs


class NotTheUsualPlate(unittest.TestCase):
    def test_bare_versions_sets_and_promos_are_dropped_from_what_is_published(self):
        got = prices._public([
            {"label": "small", "amount": 5.0, "quote": ""},
            {"label": "Kosong Hokkien Mee", "amount": 3.0, "quote": ""},
            {"label": "Party Set (serve 6-8)", "amount": 45.0, "quote": ""},
            {"label": "Labour Day promo", "amount": 2.0, "quote": ""},
            {"label": None, "amount": 6.0, "quote": ""}])
        self.assertEqual([p["amount"] for p in got], [5.0, 6.0])

    def test_ordinary_labels_are_kept(self):
        for label in ("Small", "2 pax", "Big Prawn", "Regular", "Xtra Large", "Fried Hokkien Noodle"):
            self.assertEqual(len(prices._public([{"label": label, "amount": 5.0, "quote": ""}])), 1, label)


class Stale(unittest.TestCase):
    OLD = {"hash": "old", "confidence": "high", "as_of": None, "board_text": "", "rejected": [],
           "prices": [{"label": None, "amount": 5.0, "quote": "$5 plate"},
                      {"label": None, "amount": 6.0, "quote": "$6 plate"}]}

    def test_a_stale_text_read_keeps_the_prices_still_in_the_text(self):
        got = prices.current_read(self.OLD, {"hash": "new", "text": "Now only the $5 plate"})
        self.assertEqual([p["amount"] for p in got["prices"]], [5.0])

    def test_a_stale_photo_read_is_kept_as_it_was(self):
        got = prices.current_read(self.OLD, {"hash": "new", "text": None})
        self.assertEqual(len(got["prices"]), 2)

    def test_a_fresh_read_is_untouched_and_no_read_is_none(self):
        self.assertIs(prices.current_read({**self.OLD, "hash": "h"}, {"hash": "h", "text": "x"})["prices"],
                      self.OLD["prices"])
        self.assertIsNone(prices.current_read(None, {"hash": "h"}))

    def test_a_usage_limit_stops_the_run_without_losing_anything(self):
        calls = []

        class Limited:
            def text(self, prompt):
                calls.append(prompt)
                raise RuntimeError("You've hit your 5-hour limit · resets 8:10pm")

        jobs = [{"id": f"post:{i}", "hash": "h", "source": "post", "prompt": "p", "text": "t"}
                for i in range(40)]
        reads, logged = {"post:0": {"hash": "old", "prices": []}}, []
        prices.run_jobs(jobs, reads, Limited(), workers=1, log=logged.append)
        self.assertEqual(len(calls), 1)  # not one call per job
        self.assertEqual(reads, {"post:0": {"hash": "old", "prices": []}})  # the old read is still there
        self.assertTrue(any("usage limit" in m for m in logged))


class Latest(unittest.TestCase):
    def o(self, source, date):
        return {"source": source, "date": date, "prices": []}

    def test_the_newest_wins_when_the_sources_are_far_apart(self):
        self.assertEqual(prices.latest([self.o("press", "2019-03-02"), self.o("post", "2026-02-13")])["date"],
                         "2026-02-13")

    def test_a_more_trusted_source_wins_within_the_window(self):
        got = prices.latest([self.o("comment", "2026-02-13"), self.o("press", "2026-01-20")])
        self.assertEqual(got["source"], "press")

    def test_a_lone_comment_does_not_override_a_recent_price_list(self):
        got = prices.latest([self.o("comment", "2026-11-27"), self.o("press", "2026-10-02")])
        self.assertEqual(got["source"], "press")

    def test_a_post_stands_in_when_the_boards_are_long_out_of_date(self):
        got = prices.latest([self.o("post", "2026-11-27"), self.o("press", "2024-10-02")])
        self.assertEqual(got["source"], "post")

    def test_a_newer_photo_still_beats_older_press(self):
        got = prices.latest([self.o("storefront", "2026-11-27"), self.o("press", "2026-02-02")])
        self.assertEqual(got["source"], "storefront")

    def test_undated_observations_are_never_current(self):
        self.assertIsNone(prices.latest([self.o("press", None)]))
        self.assertIsNone(prices.latest([]))


class Summary(unittest.TestCase):
    def o(self, amounts, date="2026-12-02", source="storefront"):
        return {"source": source, "date": date, "date_precision": "week",
                "prices": [{"label": None, "amount": a, "quote": ""} for a in amounts]}

    def test_a_price_list_is_summarised_from_its_cheapest_to_dearest(self):
        got = prices.price_summary({"current": [self.o([6, 8, 10, 12])]})
        self.assertEqual((got["from"], got["to"], got["date"]), (6, 12, "2026-12-02"))

    def test_the_cheapest_stall_speaks_for_a_place(self):
        got = prices.price_summary({"current": [self.o([6, 8]), self.o([4, 5, 6], date="2026-01-01")]})
        self.assertEqual((got["from"], got["to"], got["date"]), (4, 6, "2026-01-01"))

    def test_a_long_menu_has_no_upper_bound(self):
        got = prices.price_summary({"current": [self.o([5, 6, 7, 8, 9, 10, 20])]})
        self.assertEqual((got["from"], got["to"]), (5, None))

    def test_nothing_current_is_no_summary(self):
        self.assertIsNone(prices.price_summary({"current": []}))
        self.assertIsNone(prices.price_summary(None))


class Chains(unittest.TestCase):
    def o(self, source, date):
        return {"source": source, "date": date, "prices": []}

    def test_a_photo_of_this_outlet_outranks_press_for_a_chain(self):
        obs = [self.o("press", "2026-07-23"), self.o("storefront", "2026-06-20")]
        self.assertEqual(prices.latest(obs)["source"], "press")
        self.assertEqual(prices.latest(obs, multi_outlet=True)["source"], "storefront")

    def test_newer_press_still_wins_over_a_much_older_photo(self):
        obs = [self.o("press", "2026-07-23"), self.o("storefront", "2025-01-01")]
        self.assertEqual(prices.latest(obs, multi_outlet=True)["source"], "press")

    def test_the_place_uses_it_only_for_multi_outlet_stalls(self):
        obs = [{"id": "a", "source": "press", "stall_key": "ahhuat", "post_key": None, "date": "2026-07-23"},
               {"id": "b", "source": "storefront", "stall_key": "ahhuat", "post_key": "p1", "date": "2026-06-20"}]
        stalls = [{"name": "Ah Huat Hokkien Prawn Mee"}]
        self.assertEqual(prices.prices_for_place(stalls, ["p1"], obs)["current"][0]["id"], "a")
        self.assertEqual(prices.prices_for_place(stalls, ["p1"], obs, {"ahhuat"})["current"][0]["id"], "b")


class OneStallTwoSpellings(unittest.TestCase):
    def test_mee_and_mei_are_one_stall_with_one_price_block(self):
        obs = [
            {"id": "a", "source": "storefront", "stall_key": "tiansengmei", "post_key": "p1", "date": "2026-11-18"},
            {"id": "b", "source": "press", "stall_key": "tianseng", "post_key": None, "date": "2026-04-01"},
            {"id": "c", "source": "post", "stall_key": None, "post_key": "p2", "date": "2026-05-16"},
        ]
        stalls = [{"name": "Tian Seng Fried Prawn Mei"}, {"name": "Tian Seng Fried Prawn Mee"}]
        got = prices.prices_for_place(stalls, ["p1", "p2"], obs)
        self.assertEqual(len(got["current"]), 1)               # not one block per spelling
        self.assertEqual({o["id"] for o in got["history"]}, {"a", "b", "c"})  # press under the other spelling still counts

    def test_press_matched_under_the_other_spelling_still_attaches(self):
        obs = [{"id": "b", "source": "press", "stall_key": "tianseng", "post_key": None, "date": "2026-04-01"}]
        got = prices.prices_for_place([{"name": "Tian Seng Fried Prawn Mei"}], [], obs)
        self.assertEqual([o["id"] for o in got["history"]], ["b"])


class SameStallOverride(unittest.TestCase):
    OBS = [
        {"id": "a", "source": "press", "stall_key": "hongheng", "post_key": None, "date": "2026-05-01"},
        {"id": "b", "source": "storefront", "stall_key": "honghengsotong", "post_key": "p1", "date": "2026-06-01"},
    ]
    STALLS = [{"name": "Hong Heng Hokkien Mee"}, {"name": "Hong Heng Fried Sotong Prawn Mee"}]

    def test_the_override_gives_one_price_block(self):
        got = prices.prices_for_place(self.STALLS, ["p1"], self.OBS, aliases={"honghengsotong": "hongheng"})
        self.assertEqual(len(got["current"]), 1)

    def test_without_it_they_stay_two_stalls(self):
        got = prices.prices_for_place(self.STALLS, ["p1"], self.OBS)
        self.assertEqual(len(got["current"]), 2)


class PressPrices(unittest.TestCase):
    OBS = [{"source": "press", "url": "u1", "stall_key": "ahhock",
            "prices": [{"label": "small", "amount": 4.0, "quote": "S$4"}, {"label": None, "amount": 6.0, "quote": "S$6"}]},
           {"source": "storefront", "url": "u2", "stall_key": "ahhock", "prices": [{"label": None, "amount": 9.0, "quote": ""}]}]

    def test_an_article_shows_the_prices_it_quoted(self):
        got = prices.attach_press_prices([{"url": "u1", "stall": "Ah Hock Hokkien Mee"}], self.OBS)
        self.assertEqual([p["amount"] for p in got[0]["prices"]], [4.0, 6.0])
        self.assertNotIn("quote", got[0]["prices"][0])  # the map needs the amounts, not the evidence

    def test_an_article_that_quoted_nothing_is_unchanged(self):
        e = {"url": "u3", "stall": "Ah Hock Hokkien Mee"}
        self.assertEqual(prices.attach_press_prices([e], self.OBS), [e])

    def test_only_press_prices_count_and_the_stall_must_match(self):
        self.assertNotIn("prices", prices.attach_press_prices([{"url": "u2", "stall": "Ah Hock Hokkien Mee"}], self.OBS)[0])
        self.assertNotIn("prices", prices.attach_press_prices([{"url": "u1", "stall": "Chuan Hokkien Mee"}], self.OBS)[0])


class Audit(unittest.TestCase):
    def setUp(self):
        self.post = make_post("Small $5 plate", post_id="111")
        self.art = {"https://x.test/a": {"text": "Ah Hock sells it for S$4.", "date": "2025-06-18T09:00:00"}}

    def obs(self, **kw):
        base = {"id": "o", "source": "press", "url": "https://x.test/a", "title": "T", "source_name": "Eatbook",
                "date": "2025-06-18", "post_key": None,
                "prices": [{"label": None, "amount": 4.0, "quote": "S$4"}]}
        return {**base, **kw}

    def run_audit(self, *obs):
        return prices.audit(obs, [self.post], self.art, today=__import__("datetime").datetime(2026, 12, 3))

    def test_a_good_observation_is_clean(self):
        self.assertEqual(self.run_audit(self.obs()), {})

    def test_a_quote_that_is_not_in_the_article_is_caught(self):
        bad = self.obs(prices=[{"label": None, "amount": 4.0, "quote": "S$4 flat"}])
        self.assertIn("quote not in the source", self.run_audit(bad))

    def test_an_amount_that_is_not_in_its_quote_is_caught(self):
        bad = self.obs(prices=[{"label": None, "amount": 5.0, "quote": "S$4"}])
        self.assertIn("amount not in its quote", self.run_audit(bad))

    def test_a_press_date_must_be_the_articles(self):
        self.assertIn("press date is not the article's", self.run_audit(self.obs(date="2025-07-01")))

    def test_missing_link_date_or_image_are_caught(self):
        got = self.run_audit(self.obs(url="", id="a"), self.obs(date=None, id="b"),
                             self.obs(source="storefront", post_key="x", id="c"))
        self.assertIn("no source link", got)
        self.assertIn("undated", got)
        self.assertIn("photo without an image id", got)

    def test_a_post_quote_is_checked_against_the_post_and_its_comments(self):
        good = self.obs(source="post", post_key=self.post.key, url="https://fb.test/p",
                        prices=[{"label": None, "amount": 5.0, "quote": "Small $5 plate"}])
        self.assertEqual(self.run_audit(good), {})
        bad = self.obs(source="post", post_key=self.post.key, url="https://fb.test/p",
                       prices=[{"label": None, "amount": 6.0, "quote": "Small $6 plate"}])
        self.assertIn("quote not in the source", self.run_audit(bad))


class ForAPlace(unittest.TestCase):
    def test_press_goes_by_stall_and_posts_go_by_post(self):
        obs = [
            {"id": "a", "source": "press", "stall_key": "ahhock", "post_key": None, "date": "2025-01-01"},
            {"id": "b", "source": "post", "stall_key": "ahhock", "post_key": "p1", "date": "2026-02-01"},
            {"id": "c", "source": "post", "stall_key": "ahhock", "post_key": "p2", "date": "2026-03-01"},
        ]
        got = prices.prices_for_place([{"name": "Ah Hock Fried Hokkien Noodles"}], ["p1"], obs)
        self.assertEqual([o["id"] for o in got["history"]], ["a", "b"])  # p2 is another outlet
        self.assertEqual([o["id"] for o in got["current"]], ["b"])
        self.assertEqual(got["history"][0]["stall"], "Ah Hock Fried Hokkien Noodles")

    def test_a_place_with_nothing_has_no_current_price(self):
        self.assertEqual(prices.prices_for_place([], [], []), {"current": [], "history": []})

    def test_each_stall_of_a_hawker_centre_has_its_own_current_price(self):
        obs = [
            {"id": "a", "source": "press", "stall_key": "ahhock", "post_key": None, "date": "2026-01-01"},
            {"id": "b", "source": "press", "stall_key": "chuan", "post_key": None, "date": "2025-01-01"},
            {"id": "c", "source": "press", "stall_key": "chuan", "post_key": None, "date": "2019-01-01"},
        ]
        stalls = [{"name": "Ah Hock Fried Hokkien Noodles"}, {"name": "Chuan Hokkien Mee"}]
        got = prices.prices_for_place(stalls, [], obs)
        self.assertEqual([o["id"] for o in got["current"]], ["a", "b"])


if __name__ == "__main__":
    unittest.main()


def _o(source, date, amount, key="a", stall="A"):
    return {"source": source, "date": date, "stall_key": key, "stall": stall,
            "prices": [{"label": "plain", "amount": amount, "quote": "x"}]}


class PriceIndex(unittest.TestCase):
    def test_nothing_to_index(self):
        self.assertIsNone(prices.price_index([], []))

    def test_now_is_median_of_current_entry_prices(self):
        cur = [_o("storefront", "2026-05-01", a, k) for a, k in [(4, "a"), (5, "b"), (6, "c"), (8, "d")]]
        now = prices.price_index(cur, cur)["views"]["entry"]["now"]
        self.assertEqual((now["n"], now["median"], now["min"], now["max"]), (4, 5.5, 4, 8))
        self.assertEqual({h["from"]: h["n"] for h in now["histogram"]}, {4: 1, 5: 1, 6: 1, 8: 1})

    def test_entry_price_is_the_cheapest_portion(self):
        o = _o("press", "2026-01-01", 8)
        o["prices"].append({"label": "big", "amount": 5, "quote": "x"})
        self.assertEqual(prices.price_index([o], [o])["views"]["entry"]["now"]["median"], 5)

    def test_by_year_skips_thin_years_and_posts(self):
        obs = [_o("press", "2024-03-01", 5, k) for k in "abc"] + [_o("press", "2023-03-01", 4, "d"),
               _o("post", "2024-04-01", 99, "e"), _o("post", "2025-04-01", 9, "f"), _o("post", "2025-05-01", 9, "g"),
               _o("post", "2025-06-01", 9, "h")]
        years = prices.price_index(obs[:1], obs)["views"]["entry"]["by_year"]
        self.assertEqual(years, [{"year": "2024", "median": 5, "n": 3}])

    def test_matched_compares_the_same_stall_far_apart(self):
        obs = [_o("press", "2022-01-01", 4), _o("storefront", "2026-01-01", 6),
               _o("press", "2025-12-01", 5, "b"), _o("storefront", "2026-01-01", 5, "b")]  # too close
        m = prices.price_index(obs[:1], obs)["views"]["entry"]["matched"]
        self.assertEqual((m["n"], m["median_from"], m["median_to"], m["median_change_pct"]), (1, 4, 6, 50))

    def test_posts_do_not_make_a_match(self):
        obs = [_o("press", "2022-01-01", 4), _o("post", "2026-01-01", 9)]
        self.assertIsNone(prices.price_index(obs[:1], obs)["views"]["entry"]["matched"])


def _sized(source, date, amounts, labels=None, key="a"):
    labels = labels or [""] * len(amounts)
    return {"source": source, "date": date, "stall_key": key, "stall": key.upper(),
            "prices": [{"label": l, "amount": a, "quote": "x"} for l, a in zip(labels, amounts)]}


class Portions(unittest.TestCase):
    def test_labels_name_the_size(self):
        o = _sized("press", "2026-01-01", [5, 8, 10], ["Small (小)", "M", "大"])
        self.assertEqual(prices.portions(o), {"S": 5, "M": 8, "L": 10})

    def test_three_bare_prices_are_small_medium_large(self):
        self.assertEqual(prices.portions(_sized("storefront", "2026-01-01", [5, 8, 10])), {"S": 5, "M": 8, "L": 10})

    def test_two_bare_prices_are_small_and_large(self):
        self.assertEqual(prices.portions(_sized("storefront", "2026-01-01", [5, 10])), {"S": 5, "L": 10})

    def test_one_price_or_a_long_menu_is_not_guessed(self):
        self.assertEqual(prices.portions(_sized("press", "2026-01-01", [6])), {})
        self.assertEqual(prices.portions(_sized("press", "2026-01-01", [5, 6, 7, 8, 9])), {})

    def test_extra_large_and_big_prawn_are_not_sizes(self):
        self.assertIsNone(prices.size_of("Extra large"))
        self.assertIsNone(prices.size_of("Big prawn"))

    def test_sizes_are_compared_with_their_own_size(self):
        cur = [_sized("storefront", "2026-05-01", [5, 8, 10], key=k) for k in "abc"]
        views = prices.price_index(cur, cur)["views"]
        self.assertEqual([views[s]["now"]["median"] for s in "SML"], [5, 8, 10])

    def test_then_vs_now_needs_enough_stalls_per_size(self):
        obs = []
        for k in "abc":
            obs += [_sized("press", "2022-01-01", [4, 8], key=k), _sized("storefront", "2026-01-01", [6, 8], key=k)]
        views = prices.price_index(obs[:1], obs)["views"]
        self.assertEqual(views["S"]["matched"]["median_change_pct"], 50)
        self.assertEqual(views["L"]["matched"]["median_change_pct"], 0)
        obs = obs[:2]  # one stall only
        self.assertIsNone(prices.price_index(obs[:1], obs)["views"]["S"]["matched"])
