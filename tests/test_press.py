import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

import press  # noqa: E402


def stall(*names):
    pats = []
    for n in names:
        pats += press.name_patterns(n)
    return {"name": names[0], "patterns": pats, "posts": 3}


def article(text, title="A title", url="https://x.test/a", date="2026-01-02T10:00:00", source="eatbook"):
    return {"source": source, "title": title, "url": url, "date": date, "text": text}


class NamePatterns(unittest.TestCase):
    def test_dish_words_are_stripped_to_the_core(self):
        self.assertEqual(press.name_patterns("Ah Huat Hokkien Prawn Mee"),
                         [{"text": "ah huat", "needs_dish": True, "strict": False}])

    def test_one_word_core_needs_a_dish_word_nearby(self):
        self.assertEqual(press.name_patterns("Chuan Fried Hokkien Prawn Mee"),
                         [{"text": "chuan", "needs_dish": True, "strict": True}])

    def test_a_latin_name_needs_a_dish_word_nearby(self):
        pats = press.name_patterns("Simon Road Hokkien Mee")
        self.assertIsNone(press.find_mention("Fatto Catto, 15 Simon Road, Singapore 545900. Matcha.", pats))
        self.assertIsNotNone(press.find_mention("Simon Road Hokkien Mee in Hougang is famous.", pats))
        ah = press.name_patterns("Ah Huat Hokkien Prawn Mee")
        self.assertIsNone(press.find_mention("Ah Huat Minced Meat Noodle in Toa Payoh. Joo Chiat Ah Huat wanton mee.", ah))
        seng = press.name_patterns("Seng Huat Prawn Noodles")
        self.assertIsNone(press.find_mention("Seng Huat Bean Curd was fined for cockroaches.", seng))
        self.assertIsNotNone(press.find_mention("Seng Huat Prawn Noodles has old-school hei mee.", seng))

    def test_generic_short_or_address_names_never_match(self):
        for n in ("Hokkien Mee", "Umami", "Golden Mile", "Blk 505 Kopitiam", "Jackson"):
            self.assertEqual(press.name_patterns(n), [], n)

    def test_the_chinese_half_of_a_bilingual_name_is_kept_even_when_the_latin_half_is_a_stop_word(self):
        pats = press.name_patterns("乌妈咪 UMAMI")
        self.assertEqual(pats, [{"text": "乌妈咪", "needs_dish": False}])  # "umami" alone is a flavour, not a stall
        self.assertIsNotNone(press.find_mention("Umami (乌妈咪) opened at 709 Geylang Road.", pats))
        self.assertIsNone(press.find_mention("A creamy, umami-rich Hokkien mee.", pats))

    def test_a_generic_chinese_half_beside_a_usable_latin_name_is_not_used(self):
        self.assertEqual([p["text"] for p in press.name_patterns("古早味 Traditional Beach Road")], ["traditional beach road"])

    def test_a_two_character_chinese_word_beside_a_latin_name_is_too_weak(self):
        self.assertEqual([p["text"] for p in press.name_patterns("HERNG好吃")], ["herng"])

    def test_chinese_name_matches_on_its_characters(self):
        self.assertEqual(press.name_patterns("豐億 FUNG YI")[0]["text"], "fung yi")
        self.assertEqual(press.name_patterns("何記"), [{"text": "何記", "needs_dish": False}])


class FindMention(unittest.TestCase):
    def test_returns_the_sentence_with_the_name(self):
        text = "Intro here. We queued for Ah Huat Hokkien Prawn Mee at Bedok. Next stall."
        got = press.find_mention(text, press.name_patterns("Ah Huat Hokkien Prawn Mee"))
        self.assertEqual(got, ("We queued for Ah Huat Hokkien Prawn Mee at Bedok.", 1))

    def test_one_word_name_alone_is_not_a_match(self):
        pats = press.name_patterns("Chuan Hokkien Mee")
        self.assertIsNone(press.find_mention("Chuan Road has a nice park.", pats))
        self.assertIsNotNone(press.find_mention("Try Chuan Fried Hokkien Mee here.", pats))

    def test_one_word_name_is_not_fooled_by_other_dishes(self):
        pats = press.name_patterns("Chuan Hokkien Mee")
        self.assertIsNone(press.find_mention("Hokkien Mee at Yew Chuan Claypot Rice", pats))
        self.assertIsNone(press.find_mention("Pian Er Chuan 片儿川 (¥25), Longjing Prawns (¥108)", pats))

    def test_a_one_word_name_used_as_an_adjective_is_not_the_stall(self):
        pats = press.name_patterns("Shiok Hokkien Mee")
        title = "Swee Guan Hokkien Mee: Shiok charcoal-fried hokkien mee since 1968 at Geylang"
        self.assertIsNone(press.find_mention(title, pats))
        self.assertIsNotNone(press.find_mention("Mitchell started Shiok Hokkien Mee at Golden Mile.", pats))
        self.assertIsNotNone(press.find_mention("Shiok Fried Hokkien Prawn Mee opens in Newton.", pats))
        self.assertIsNone(press.find_mention("Try Shiok, Hokkien Mee lovers.", pats))

    def test_a_distinctive_one_word_name_needs_only_a_dish_word_after_it(self):
        pats = press.name_patterns("The Neighbourwok")
        self.assertIsNotNone(press.find_mention("The Neighbourwok has popular hokkien mee in Bukit Batok.", pats))
        self.assertIsNone(press.find_mention("The Neighbourwok opened a cafe with great coffee.", pats))
        herng = press.name_patterns("HERNG好吃")
        self.assertIsNotNone(press.find_mention("I spotted HERNG Hao Chi Hokkien Mee at #01-52.", herng))

    def test_house_and_seafood_are_not_stall_names(self):
        self.assertEqual(press.name_patterns("有面儿 NOODLE HOUSE"), [{"text": "有面儿", "needs_dish": False}])
        self.assertEqual(press.name_patterns("SINGAPORE FRIED HOKKIEN MEE & SEAFOOD"), [])

    def test_whole_words_only(self):
        pats = press.name_patterns("Ah Huat Hokkien Mee")
        self.assertIsNone(press.find_mention("Ah Huatsapp is not a stall.", pats))

    def test_curly_apostrophes_and_case(self):
        pats = press.name_patterns("Hong Heng")
        self.assertIsNotNone(press.find_mention("HONG HENG fried sotong prawn mee is great.", pats))

    def test_long_sentences_are_clipped(self):
        text = "word " * 200 + "Ah Huat Hokkien Mee" + " word" * 200
        got = press.find_mention(text, press.name_patterns("Ah Huat Hokkien Mee"))
        self.assertLessEqual(len(got[0]), press.SNIPPET_CHARS + 2)
        self.assertIn("Ah Huat", got[0])

    def test_counts_every_mention(self):
        pats = press.name_patterns("Ah Huat Hokkien Mee")
        self.assertEqual(press.find_mention("Ah Huat hokkien is good. Go to ah huat hokkien. Ah Huat hokkien!", pats)[1], 3)

    def test_related_entries_list_is_not_coverage(self):
        pats = press.name_patterns("Ah Huat Hokkien Mee")
        text = "A review of Other Stall. Other Related Entries Ah Huat Hokkien Mee (Bedok) * Follow @Blog on X"
        self.assertIsNone(press.find_mention(text, pats))


class MatchArticles(unittest.TestCase):
    def test_groups_by_stall_newest_first(self):
        stalls = {"ahhuat": stall("Ah Huat Hokkien Mee")}
        arts = [article("Ah Huat Hokkien Mee rocks.", url="https://x.test/1", date="2025-01-01T00:00:00"),
                article("Also Ah Huat prawn.", url="https://x.test/2", date="2026-01-01T00:00:00"),
                article("Nothing relevant.", url="https://x.test/3")]
        got = press.match_articles(arts, stalls, {"eatbook": "Eatbook"})
        self.assertEqual([e["url"] for e in got["ahhuat"]], ["https://x.test/2", "https://x.test/1"])
        self.assertEqual(got["ahhuat"][0]["source_name"], "Eatbook")
        self.assertEqual(got["ahhuat"][0]["date"], "2026-01-01")

    def test_articles_about_the_stall_rank_first(self):
        stalls = {"ahhuat": stall("Ah Huat Hokkien Mee")}
        roundup = article("Ah Huat hokkien. Ah Huat hokkien. Ah Huat hokkien.", url="r", date="2026-01-01T00:00:00")
        review = article("Ah Huat hokkien once.", title="Ah Huat Hokkien Mee review", url="v", date="2020-01-01T00:00:00")
        passing = article("Ah Huat hokkien once.", url="p", date="2026-06-01T00:00:00")
        got = press.match_articles([passing, roundup, review], stalls)["ahhuat"]
        self.assertEqual([e["url"] for e in got], ["v", "r", "p"])
        self.assertTrue(got[0]["focus"])

    def test_excerpt_comes_from_the_body_not_the_title(self):
        stalls = {"ahhuat": stall("Ah Huat Hokkien Mee")}
        a = article("Intro. We loved Ah Huat Hokkien Mee on our visit. Bye.", title="Ah Huat Hokkien Mee review")
        got = press.match_articles([a], stalls)["ahhuat"][0]
        self.assertEqual(got["snippet"], "We loved Ah Huat Hokkien Mee on our visit.")
        self.assertTrue(got["focus"])

    def test_excerpt_falls_back_to_the_title_when_the_body_never_names_the_stall(self):
        stalls = {"ahhuat": stall("Ah Huat Hokkien Mee")}
        got = press.match_articles([article("A body about something else.", title="Ah Huat Hokkien Mee review")], stalls)
        self.assertEqual(got["ahhuat"][0]["snippet"], "Ah Huat Hokkien Mee review")
        self.assertEqual(got["ahhuat"][0]["mentions"], 0)

    def test_a_body_only_mention_is_not_focus(self):
        stalls = {"ahhuat": stall("Ah Huat Hokkien Mee")}
        got = press.match_articles([article("Try Ah Huat Hokkien Mee too.", title="A roundup")], stalls)
        self.assertFalse(got["ahhuat"][0]["focus"])

    def test_title_counts(self):
        stalls = {"ahhuat": stall("Ah Huat Hokkien Mee")}
        got = press.match_articles([article("body", title="Ah Huat Hokkien Mee review")], stalls)
        self.assertIn("ahhuat", got)


class StallsFromNames(unittest.TestCase):
    def test_spelling_variants_merge_and_posts_are_counted(self):
        names = {"1": [{"name": "AhJie Hokkien Mee"}], "2": [{"name": "Ah Jie Hokkien Mee"}],
                 "3": [{"name": "Hokkien Mee"}]}
        got = press.stalls_from_names(names)
        self.assertEqual(list(got), ["ahjie"])
        self.assertEqual(got["ahjie"]["posts"], 2)
        self.assertEqual({p["text"] for p in got["ahjie"]["patterns"]}, {"ahjie", "ah jie"})

    def test_per_stall_queries_need_enough_posts(self):
        names = {"1": [{"name": "Ah Huat Hokkien Mee"}], "2": [{"name": "Ah Huat Hokkien Mee"}],
                 "3": [{"name": "Tian Seng Fried Mee"}]}
        self.assertEqual(press.per_stall_queries(press.stalls_from_names(names)), ["ah huat"])


class Displayed(unittest.TestCase):
    def test_venue_names_are_not_stalls(self):
        from mentions import Mention
        names = {"1": [{"name": "Golden Mile"}, {"name": "Ah Huat Hokkien Mee"}]}
        m = Mention("1", "resolved", ("x",), "x", "GOLDEN MILE FOOD CENTRE SINGAPORE 199589", 1.0, 103.0, "pid")
        keys = press.displayed_stall_keys(names, [m])
        self.assertEqual(keys, {"ahhuat"})
        self.assertEqual(list(press.stalls_from_names(names, only=keys)), ["ahhuat"])


class VenueNamedStall(unittest.TestCase):
    def test_a_stall_named_after_its_market_is_not_matched_by_that_name(self):
        from mentions import Mention
        names = {"1": [{"name": "BOON KENG FRIED HOKKIEN PRAWN MEE", "source": "sign", "confidence": "high"}],
                 "2": [{"name": "Boon Keng / 文庆", "source": "sign", "confidence": "high"}]}
        address = "17 UPPER BOON KENG ROAD UPPER BOON KENG MARKET AND FOOD CENTRE SINGAPORE 380017"
        ms = [Mention(k, "resolved", ("x",), "x", address, 1.0, 103.0, "pid") for k in names]
        self.assertEqual(press.displayed_stall_keys(names, ms), set())


class FoldedNames(unittest.TestCase):
    """A stall shown under one spelling still collects press filed under another."""

    def test_a_stall_is_matched_under_every_spelling_its_posts_use(self):
        from mentions import Mention
        names = {"1": [{"name": "Sing Hi Noodles"}], "2": [{"name": "SING HI FRY"}]}
        ms = [Mention(k, "resolved", ("x",), "x", "322 HOUGANG AVENUE 5 SINGAPORE 530322", 1.0, 103.0, "pid")
              for k in names]
        self.assertEqual(press.displayed_stall_keys(names, ms), {"singhi", "singhifry"})

    def test_press_filed_under_the_other_spelling_shows_at_the_place(self):
        e = {"url": "u1", "date": "2026-01-01", "title": "Sing Hi Fry: is it worth the hype?"}
        canon = press.place_canon("322 HOUGANG AVENUE 5", ["singhi", "singhifry"])
        got = press.press_for_place([{"name": "Sing Hi Noodles"}], {"singhifry": [e]}, canon)
        self.assertEqual([x["url"] for x in got], ["u1"])
        self.assertEqual(got[0]["stall"], "Sing Hi Noodles")

    def test_without_the_fold_it_would_be_lost(self):
        e = {"url": "u1", "date": "2026-01-01", "title": "t"}
        self.assertEqual(press.press_for_place([{"name": "Sing Hi Noodles"}], {"singhifry": [e]}), [])


class ForPlace(unittest.TestCase):
    def test_merges_stalls_dedupes_and_names_the_stall(self):
        e1 = {"url": "u1", "date": "2025-01-01", "title": "t"}
        e2 = {"url": "u2", "date": "2026-01-01", "title": "t"}
        data = {"ahhuat": [e1, e2], "chuan": [e1]}
        got = press.press_for_place([{"name": "Ah Huat Hokkien Mee"}, {"name": "Chuan Hokkien Mee"}], data)
        self.assertEqual([e["url"] for e in got], ["u2", "u1"])
        self.assertEqual(got[1]["stall"], "Ah Huat Hokkien Mee")


class Fetch(unittest.TestCase):
    class Resp:
        def __init__(self, status, body=()):
            self.status_code, self._b = status, body

        def json(self):
            return list(self._b)

    class Session:
        def __init__(self, by_host):
            self.by_host, self.calls = by_host, []

        def get(self, url, **kw):
            self.calls.append((url, kw["params"]["search"]))
            return self.by_host[url.split("/")[2]]

    def test_blocked_site_costs_one_request_and_others_still_run(self):
        ok = Fetch.Resp(200, [{"link": "https://ok.test/a", "title": {"rendered": "T &amp; U"},
                               "date": "2026-01-01T00:00:00", "content": {"rendered": "<p>Hi</p>"}}])
        sources = [{"id": "bad", "name": "Bad", "api": "https://bad.test/wp"},
                   {"id": "ok", "name": "Ok", "api": "https://ok.test/wp"}]
        session = Fetch.Session({"bad.test": Fetch.Resp(403), "ok.test": ok})
        cache = {"articles": {}, "queries": {}}
        press.fetch(sources, {"bad": ["a", "b"], "ok": ["a"]}, cache, session, log=lambda *_: None,
                    sleep=lambda _: None)
        self.assertEqual(len([c for c in session.calls if "bad.test" in c[0]]), 1)
        self.assertEqual(cache["articles"]["https://ok.test/a"]["title"], "T & U")
        self.assertEqual(cache["articles"]["https://ok.test/a"]["text"], "Hi")
        self.assertNotIn("bad|a", cache["queries"])

    def test_a_network_error_is_retried_then_that_query_alone_is_skipped(self):
        class Flaky(Fetch.Session):
            def get(self, url, **kw):
                self.calls.append((url, kw["params"]["search"]))
                if kw["params"]["search"] == "bad":
                    raise ConnectionError("timed out")
                return Fetch.Resp(200, [{"link": "https://ok.test/a", "title": {"rendered": "T"},
                                         "date": "2026-01-01T00:00:00", "content": {"rendered": "x"}}])
        sources = [{"id": "ok", "name": "Ok", "api": "https://ok.test/wp"}]
        session, cache = Flaky({}), {"articles": {}, "queries": {}}
        press.fetch(sources, {"ok": ["bad", "good"]}, cache, session, log=lambda *_: None, sleep=lambda _: None)
        self.assertEqual(sum(1 for c in session.calls if c[1] == "bad"), press.RETRIES)
        self.assertNotIn("ok|bad", cache["queries"])
        self.assertIn("ok|good", cache["queries"])
        self.assertIn("https://ok.test/a", cache["articles"])

    def test_only_deep_queries_read_every_page(self):
        full = [{"link": f"https://ok.test/{i}", "title": {"rendered": "T"}, "date": "2026-01-01T00:00:00",
                 "content": {"rendered": "x"}} for i in range(press.PER_PAGE)]  # a full page: more may follow
        pages = []

        class Pager(Fetch.Session):
            def get(self, url, **kw):
                pages.append((kw["params"]["search"], kw["params"]["page"]))
                return Fetch.Resp(200, full)
        sources = [{"id": "ok", "name": "Ok", "api": "https://ok.test/wp"}]
        press.fetch(sources, {"ok": ["dish", "stall"]}, {"articles": {}, "queries": {}}, Pager({}),
                    log=lambda *_: None, sleep=lambda _: None, deep={"dish"})
        self.assertEqual(sum(1 for q, _ in pages if q == "dish"), press.MAX_PAGES)
        self.assertEqual([pg for q, pg in pages if q == "stall"], [1])

    def test_finished_queries_are_not_repeated(self):
        sources = [{"id": "ok", "name": "Ok", "api": "https://ok.test/wp"}]
        session = Fetch.Session({"ok.test": Fetch.Resp(200, [])})
        cache = {"articles": {}, "queries": {"ok|a": 0}}
        press.fetch(sources, {"ok": ["a"]}, cache, session, log=lambda *_: None, sleep=lambda _: None)
        self.assertEqual(session.calls, [])


def feed_xml(*items):
    body = "".join(
        f"<item><title>{t}</title><link>{u}</link><pubDate>{(d[0] if d else 'Tue, 29 Sep 2026 01:52:57 +0000')}</pubDate>"
        f"<description>excerpt</description>"
        f"<content:encoded><![CDATA[{c}]]></content:encoded></item>" for t, u, c, *d in items)
    return ('<?xml version="1.0"?><rss xmlns:content="http://purl.org/rss/1.0/modules/content/">'
            f"<channel>{body}</channel></rss>")


class FeedSession:
    """Serves page N of a feed from a list of XML strings; 404 past the end."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, **kw):
        n = kw["params"]["paged"]
        self.asked.append(n)
        r = type("R", (), {})()
        r.status_code = 200 if n <= len(self.pages) else 404
        r.text = self.pages[n - 1] if n <= len(self.pages) else ""
        return r


SRC = {"id": "lic", "name": "Lic", "feed": "https://lic.test/feed/"}


class CleanHtml(unittest.TestCase):
    BODY = "<p>Ah Huat Hokkien Prawn Mee is great.</p>"

    def text(self, tail):
        return press.to_text(press.clean_html(self.BODY + tail))

    def test_embedded_related_post_card_is_dropped(self):
        tail = ('<p><iframe class="wp-embedded-content" title="Netizens choice: Chuan Fried Hokkien Prawn Mee" '
                'src="x"></iframe></p><blockquote class="wp-embedded-content"><a>Chuan Fried Hokkien Prawn Mee</a></blockquote>')
        self.assertEqual(self.text(tail), "Ah Huat Hokkien Prawn Mee is great.")

    def test_people_also_read_and_everything_after_is_dropped(self):
        tail = ('<p><em><strong>People also read:</strong></em></p><p><a href="u">Chuan Hokkien Mee guide</a></p>'
                '<p>The post <a>Title</a> appeared first on <a>SETHLUI.com</a>.</p>')
        self.assertEqual(self.text(tail), "Ah Huat Hokkien Prawn Mee is great.")

    def test_an_also_read_line_is_dropped_but_the_text_around_it_stays(self):
        html = self.BODY + '<p><strong>Also read:</strong> <a href="u">Chuan Hokkien Mee opens</a></p><p>More text.</p>'
        self.assertEqual(press.to_text(press.clean_html(html)), "Ah Huat Hokkien Prawn Mee is great. More text.")

    def test_paragraphs_with_attributes_are_handled(self):
        tail = ('<p dir="ltr" data-path-to-node="1"><em><strong>People also read:</strong></em></p>'
                '<p dir="ltr"><a href="u">Where is the best Chuan Hokkien Mee?</a></p>'
                '<p dir="ltr">The post <a>T</a> appeared first on <a>SETHLUI.com</a>.</p>')
        self.assertEqual(self.text(tail), "Ah Huat Hokkien Prawn Mee is great.")

    def test_label_variants_seen_on_sethlui(self):
        for label in ('<p><em><strong>People also read:<br />\n</strong></em></p>',   # line break inside
                      '<p><em><strong>People also read</strong></em>:</p>',            # colon outside the tags
                      '<p><strong>People also read : </strong></p>'):                  # space before the colon
            tail = label + '<p><a href="u">Where is the best Chuan Hokkien Mee?</a></p>'
            self.assertEqual(self.text(tail), "Ah Huat Hokkien Prawn Mee is great.", label)

    def test_a_parenthetical_also_read_link_is_dropped_from_inside_a_paragraph(self):
        html = '<p>There are 12 new stalls. (Also read: <strong><a href="u">Chuan Hokkien Mee list </a></strong>) They include:</p>'
        self.assertEqual(press.to_text(press.clean_html(html)), "There are 12 new stalls. They include:")

    def test_feed_footer_is_dropped(self):
        tail = "<p>The post <a>Other Stall Hokkien Mee</a> appeared first on <a>SETHLUI.com</a>.</p>"
        self.assertEqual(self.text(tail), "Ah Huat Hokkien Prawn Mee is great.")

    def test_a_stall_named_only_in_a_related_card_no_longer_matches(self):
        text = self.text('<p>Fine.</p><blockquote class="wp-embedded-content">Chuan Fried Hokkien Prawn Mee</blockquote>')
        self.assertIsNone(press.find_mention(text, press.name_patterns("Chuan Fried Hokkien Prawn Mee")))


class FeedCrawl(unittest.TestCase):
    def run_crawl(self, pages, cache=None, source=SRC):
        cache = cache if cache is not None else {"articles": {}, "queries": {}}
        s = FeedSession(pages)
        ok = press.crawl_feed(s, source, cache, log=lambda *_: None, sleep=lambda _: None)
        return ok, cache, s

    def test_parses_full_text_and_date(self):
        got = press.parse_feed(SRC, feed_xml(("A &amp; B", "https://lic.test/a", "<p>Hokkien mee <b>rocks</b></p>")))
        self.assertEqual(got[0]["title"], "A & B")
        self.assertEqual(got[0]["text"], "Hokkien mee rocks")
        self.assertTrue(got[0]["date"].startswith("2026-09-29"))

    def test_stray_control_characters_are_tolerated(self):
        got = press.parse_feed(SRC, feed_xml(("T", "https://lic.test/a", "teeth \x0bgums hokkien")))
        self.assertEqual(got[0]["text"], "teeth gums hokkien")

    def test_a_page_that_is_not_xml_is_skipped_not_fatal(self):
        pages = [feed_xml(("T1", "https://lic.test/1", "hokkien")), "<rss><broken",
                 feed_xml(("T3", "https://lic.test/3", "hokkien"))]
        ok, cache, _ = self.run_crawl(pages)
        self.assertTrue(ok)
        self.assertEqual(sorted(cache["articles"]), ["https://lic.test/1", "https://lic.test/3"])

    def test_walks_to_the_last_page_and_keeps_only_dish_articles(self):
        pages = [feed_xml(("T1", "https://lic.test/1", "hokkien mee"), ("T2", "https://lic.test/2", "a hotel opening")),
                 feed_xml(("T3", "https://lic.test/3", "prawn noodles"))]
        ok, cache, s = self.run_crawl(pages)
        self.assertTrue(ok)
        self.assertEqual(sorted(cache["articles"]), ["https://lic.test/1", "https://lic.test/3"])
        self.assertEqual(s.asked, [1, 2, 3])
        self.assertIn("lic|feed-complete", cache["queries"])

    def test_a_finished_feed_stops_at_the_first_page_older_than_last_time(self):
        d = lambda day: f"Mon, {day:02d} Sep 2026 01:00:00 +0000"
        # page 2 holds an article with no dish word: it is never cached, yet must count as seen
        old = [feed_xml(("T3", "https://lic.test/3", "hokkien", d(3))),
               feed_xml(("T2", "https://lic.test/2", "a hotel", d(2))),
               feed_xml(("T1", "https://lic.test/1", "hokkien", d(1)))]
        _, cache, _ = self.run_crawl(old)
        newer = [feed_xml(("T4", "https://lic.test/4", "hokkien", d(4)), ("T3", "https://lic.test/3", "hokkien", d(3)))] + old
        _, cache, s = self.run_crawl(newer, cache)
        self.assertIn("https://lic.test/4", cache["articles"])
        self.assertEqual(s.asked, [1, 2])

    def test_max_pages_stops_the_walk(self):
        pages = [feed_xml((f"T{i}", f"https://lic.test/{i}", "hokkien")) for i in range(1, 6)]
        _, cache, s = self.run_crawl(pages, source={**SRC, "max_pages": 2})
        self.assertEqual(s.asked, [1, 2])

    def test_a_refusal_is_reported_and_keeps_what_was_read(self):
        class Refuse(FeedSession):
            def get(self, url, **kw):
                r = super().get(url, **kw)
                if kw["params"]["paged"] == 2:
                    r.status_code = 403
                return r
        cache = {"articles": {}, "queries": {}}
        s = Refuse([feed_xml(("T1", "https://lic.test/1", "hokkien")), "x"])
        ok = press.crawl_feed(s, SRC, cache, log=lambda *_: None, sleep=lambda _: None)
        self.assertFalse(ok)
        self.assertIn("https://lic.test/1", cache["articles"])
        self.assertNotIn("lic|feed-complete", cache["queries"])

    def test_an_interrupted_walk_resumes_a_few_pages_back(self):
        pages = [feed_xml((f"T{i}", f"https://lic.test/{i}", "hokkien")) for i in range(1, 11)]
        cache = {"articles": {}, "queries": {"lic|feed-page": 8}}
        _, cache, s = self.run_crawl(pages, cache)
        self.assertEqual(s.asked[0], 8 - press.FEED_RESUME_BACK)


if __name__ == "__main__":
    unittest.main()
