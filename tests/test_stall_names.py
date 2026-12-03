import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(__file__))
from helpers import make_post  # noqa: E402

import stall_names  # noqa: E402
from locations import SOURCE_SIGN, extract_candidates  # noqa: E402


def img(post_id, n, kind="storefront"):
    return {"image_id": f"{post_id}_{n}", "post_id": post_id,
            "image_type": kind, "local_path": f"/nonexistent/{post_id}_{n}.jpg"}


class FakeClient:
    """Stands in for anthropic.Anthropic; replies from a dict by call order."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls += 1
        block = SimpleNamespace(type="tool_use", input=self.replies.pop(0))
        return SimpleNamespace(content=[block])


class SelectionTests(unittest.TestCase):
    def test_only_storefront_posts_without_a_text_name_are_read(self):
        with_name = make_post("Shiok HKM was great", post_id="1")
        plain = make_post("so good", post_id="2")
        no_photo = make_post("so good", post_id="3")
        labels = [img("1", 0), img("2", 0), img("2", 1, "noodles"), img("9", 0)]
        by_post = stall_names.storefront_images(labels)
        need = stall_names.posts_needing_sign_read([with_name, plain, no_photo], by_post)
        self.assertEqual([p.post_id for p in need], ["2"])

    def test_a_post_whose_only_text_name_is_an_address_still_needs_its_sign_read(self):
        post = make_post("back at Block 90 Whampoa Drive, #01-59, Singapore 320090", post_id="1")
        by_post = stall_names.storefront_images([img("1", 0)])
        with mock.patch.object(stall_names, "text_names", return_value=["Block 90 Whampoa Drive"]):
            need = stall_names.posts_needing_sign_read([post], by_post)
        self.assertEqual([p.post_id for p in need], ["1"])


class ReadTests(unittest.TestCase):
    def test_the_prompt_asks_for_both_scripts_and_rules_out_dish_lines(self):
        # A sign with "FIRE MONKEY" under 火候福建面 was once read as the Chinese only.
        self.assertIn("ENGLISH NAME / 中文名", stall_names.PROMPT)
        self.assertIn("never drop the English name", stall_names.PROMPT)
        self.assertIn("not the name", stall_names.PROMPT)

    def test_the_prompt_keeps_a_logo_name_with_the_dish_line_beside_it(self):
        # Mdm Zhang's sign: logo "Mdm Zhang" beside "FRIED HOKKIEN MEE".
        self.assertIn("Mdm Zhang Fried Hokkien Mee", stall_names.PROMPT)

    def test_a_bilingual_spelling_is_shown_in_full_even_when_not_the_commonest(self):
        posts = [names("Ho Kee"), names("Ho Kee"), names("HO KEE / 何記")]
        [s] = stall_names.consolidate_stalls(posts, "X")
        self.assertEqual((s["name"], s["count"]), ("HO KEE / 何記", 3))

    def test_a_chinese_only_spelling_joins_the_bilingual_name_that_contains_it(self):
        posts = [names("何記"), names("何記"), names("HO KEE / 何記")]
        [s] = stall_names.consolidate_stalls(posts, "X")
        self.assertEqual((s["name"], s["count"]), ("HO KEE / 何記", 3))

    def test_chinese_only_names_with_no_english_anywhere_stay_as_they_are(self):
        [s] = stall_names.consolidate_stalls([names("泉記熟食"), names("泉記熟食")], "X")
        self.assertEqual((s["name"], s["count"]), ("泉記熟食", 2))

    def test_a_misspelt_dish_word_does_not_make_a_second_stall(self):
        # "Mei" is not a dish word stall_key strips, so the keys differ: "tiansengmei" vs "tianseng".
        posts = [names("Tian Seng Fried Prawn Mei")] * 3 + [names("Tian Seng Fried Prawn Mee")] * 2
        [s] = stall_names.consolidate_stalls(posts, "X")
        self.assertEqual((s["name"], s["count"]), ("Tian Seng Fried Prawn Mei", 5))

    SAME = [{"address": "30 SENG POH ROAD",
             "names": ["Hong Heng Hokkien Mee", "Hong Heng Fried Sotong Prawn Mee"]}]

    def test_a_same_stall_override_merges_two_names_at_its_own_place(self):
        posts = [names("Hong Heng Fried Sotong Prawn Mee")] * 3 + [names("Hong Heng Hokkien Mee")]
        [s] = stall_names.consolidate_stalls(posts, "30 SENG POH ROAD TIONG BAHRU MARKET", same_stall=self.SAME)
        self.assertEqual((s["name"], s["count"]), ("Hong Heng Hokkien Mee", 4))  # the first name, though the other is commoner

    def test_the_same_names_at_another_place_stay_two_stalls(self):
        posts = [names("Hong Heng Fried Sotong Prawn Mee")] * 2 + [names("Hong Heng Hokkien Mee")] * 2
        got = stall_names.consolidate_stalls(posts, "1 OTHER ROAD", same_stall=self.SAME)
        self.assertEqual(len(got), 2)

    def test_place_aliases_are_scoped_to_the_address(self):
        a = stall_names.place_aliases("30 Seng Poh Road, Singapore", self.SAME)
        self.assertEqual(a, {"honghengsotong": "hongheng"})
        self.assertEqual(stall_names.place_aliases("1 Other Road", self.SAME), {})

    def test_only_short_extensions_of_a_long_enough_key_fold(self):
        fold = stall_names.fold_prefix_keys
        self.assertEqual(fold(["tianseng", "tiansengmei"]), {"tianseng": "tianseng", "tiansengmei": "tianseng"})
        self.assertEqual(fold(["ahhuat", "ahhuatpunggol"])["ahhuatpunggol"], "ahhuatpunggol")  # a different name
        self.assertEqual(fold(["ah", "ahmei"])["ahmei"], "ahmei")  # too short a root to trust

    def test_a_lowercase_english_half_is_capitalised(self):
        [s] = stall_names.consolidate_stalls([names("chuan fried hokkien prawn mee 川炒福建虾面")], "X")
        self.assertEqual(s["name"], "Chuan Fried Hokkien Prawn Mee 川炒福建虾面")

    def test_a_bilingual_read_keys_on_its_english_half(self):
        self.assertEqual(stall_names.stall_key("FIRE MONKEY / 火候福建面"),
                         stall_names.stall_key("Fire Monkey"))

    def test_a_curated_real_name_is_not_generic_and_has_a_key(self):
        self.assertFalse(stall_names.is_generic("SINGAPORE FRIED HOKKIEN MEE"))
        self.assertIsNotNone(stall_names.stall_key("Singapore Fried Hokkien Mee"))
        self.assertTrue(stall_names.is_generic("SG Hokkien Prawn Mee"))

    def test_low_confidence_and_null_names_are_not_used(self):
        self.assertFalse(stall_names.usable({"name": None, "confidence": "high"}))
        self.assertFalse(stall_names.usable({"name": "Ah Ong", "confidence": "low"}))
        self.assertTrue(stall_names.usable({"name": "Ah Ong", "confidence": "medium"}))

    def test_dish_names_are_not_stall_names(self):
        for generic in ["Hokkian Mie", "SG Hokkien Mie", "Fried Hokkien Prawn Mee"]:
            self.assertFalse(stall_names.usable(
                {"name": generic, "confidence": "high"}), generic)
        for stall in ["Chuan Fried Hokkien Prawn Mee", "輝記", "FAT FAT"]:
            self.assertTrue(stall_names.usable({"name": stall, "confidence": "high"}), stall)

    def test_normalise_rejects_unknown_confidence(self):
        got = stall_names.normalise_read({"name": " X ", "confidence": "sure"})
        self.assertEqual((got["name"], got["confidence"]), ("X", "low"))

    def test_read_sign_returns_tool_input(self):
        with tempfile.NamedTemporaryFile(suffix=".jpg") as f:
            f.write(b"\xff\xd8fake")
            f.flush()
            client = FakeClient([{"name": "Ah Ong Hokkien Mee", "confidence": "high",
                                  "evidence": "signboard"}])
            got = stall_names.read_sign(client, f.name)
        self.assertEqual(got["name"], "Ah Ong Hokkien Mee")


class CliReadTests(unittest.TestCase):
    def fake_claude(self, stdout):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "claude")
        with open(path, "w") as f:
            f.write(f"#!/bin/sh\ncat <<'EOF'\n{stdout}\nEOF\n")
        os.chmod(path, 0o755)
        return path

    def test_structured_output_becomes_a_read(self):
        out = json.dumps({"is_error": False, "structured_output": {
            "name": "Ah Ong", "confidence": "high", "evidence": "sign"}})
        got = stall_names.read_sign_cli("x.jpg", claude_bin=self.fake_claude(out))
        self.assertEqual(got["name"], "Ah Ong")

    def test_cli_error_raises(self):
        out = json.dumps({"is_error": True, "result": "Not logged in"})
        with self.assertRaisesRegex(RuntimeError, "Not logged in"):
            stall_names.read_sign_cli("x.jpg", claude_bin=self.fake_claude(out))
        with self.assertRaisesRegex(RuntimeError, "no JSON"):
            stall_names.read_sign_cli("x.jpg", claude_bin=self.fake_claude("garbage"))


class RunTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def labels(self, post_id, n):
        out = []
        for i in range(n):
            path = os.path.join(self.dir.name, f"{post_id}_{i}.jpg")
            with open(path, "wb") as f:
                f.write(b"\xff\xd8")
            out.append(dict(img(post_id, i), local_path=path))
        return out

    def test_cached_images_are_not_read_again_and_limit_applies(self):
        post = make_post("so good", post_id="2")
        labels = self.labels("2", 3)
        reads = {"2_0": {"name": None, "confidence": "low", "evidence": ""}}
        client = FakeClient([{"name": "A", "confidence": "high", "evidence": ""}])
        read = lambda path: stall_names.read_sign(client, path)  # noqa: E731
        n = stall_names.run([post], labels, reads, read, limit=1, log=lambda *_: None)
        self.assertEqual((n, client.calls), (1, 1))
        self.assertEqual(set(reads), {"2_0", "2_1"})

    def test_api_error_skips_the_image_and_continues(self):
        post = make_post("so good", post_id="2")
        labels = self.labels("2", 2)

        class Flaky(FakeClient):
            def _create(self, **kw):
                if self.calls == 0:
                    self.calls += 1
                    raise RuntimeError("rate limited")
                return super()._create(**kw)

        reads = {}
        client = Flaky([{"name": "B", "confidence": "high", "evidence": ""}])
        read = lambda path: stall_names.read_sign(client, path)  # noqa: E731
        stall_names.run([post], labels, reads, read, log=lambda *_: None)
        self.assertEqual(list(reads), ["2_1"])


class RecordTests(unittest.TestCase):
    def test_text_name_first_then_best_sign_without_duplicates(self):
        post = make_post("Shiok HKM was great", post_id="1")
        by_post = stall_names.storefront_images([img("1", 0), img("1", 1), img("1", 2)])
        reads = {
            "1_0": {"name": "Ah Ong", "confidence": "medium", "evidence": "a"},
            "1_1": {"name": "Ah Huat", "confidence": "high", "evidence": "b"},
            "1_2": {"name": "shiok hokkien mee", "confidence": "high", "evidence": "c"},
        }
        [rec] = stall_names.build_records([post], by_post, reads)
        self.assertEqual(
            [(n["name"], n["source"]) for n in rec["names"]],
            [("Shiok Hokkien Mee", "text"), ("Ah Huat", "sign"), ("Ah Ong", "sign")])

    def test_post_with_nothing_has_no_record(self):
        post = make_post("so good", post_id="1")
        self.assertEqual(stall_names.build_records([post], {}, {}), [])

    def test_sign_names_by_post_reads_only_signs_and_tolerates_missing_file(self):
        self.assertEqual(stall_names.sign_names_by_post("/nonexistent.json"), {})
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump([{"post_key": "1", "names": [
                {"name": "T", "source": "text"}, {"name": "S", "source": "sign"}]},
                {"post_key": "2", "names": [{"name": "T", "source": "text"}]}], f)
        self.addCleanup(os.unlink, f.name)
        self.assertEqual(stall_names.sign_names_by_post(f.name), {"1": ["S"]})


def names(*ns):
    return [{"name": n, "source": "sign"} for n in ns]


class ConsolidateTests(unittest.TestCase):
    ADDR = "80 CIRCUIT ROAD CIRCUIT ROAD MARKET AND FOOD CENTRE SINGAPORE 370080"

    def test_spelling_variants_merge_and_count_posts_not_mentions(self):
        posts = [names("Chuan Fried Hokkien Prawn Mee", "Chuan Hokkien Mee"),
                 names("Chuan Hokkien Mee"), names("CHUAN FRIED HOKKIEN PRAWN MEE")]
        self.assertEqual(stall_names.consolidate_stalls(posts, self.ADDR),
                         [{"name": "Chuan Fried Hokkien Prawn Mee", "count": 3}])

    def test_ah_jie_spellings_merge(self):
        posts = [names("AhJie Hokkien Mee"), names("Ah Jie Hokkien Mee")]
        [s] = stall_names.consolidate_stalls(posts, "721 ANG MO KIO AVENUE 8")
        self.assertEqual(s["count"], 2)

    def test_venue_names_addresses_and_places_are_dropped(self):
        addr = "505 BEACH ROAD GOLDEN MILE FOOD CENTRE SINGAPORE 199583"
        posts = [names("golden mile", "B1 golden mile food centre", "Block 80 Circuit Road",
                       "Tampines St 82 Blk 844 Kopitiam", "Shiok Hokkien Mee")]
        self.assertEqual([s["name"] for s in stall_names.consolidate_stalls(posts, addr)],
                         ["Shiok Hokkien Mee"])

    def test_a_chain_mentioned_in_text_does_not_count_where_a_sign_names_another_stall(self):
        text = lambda *ns: [{"name": n, "source": "text"} for n in ns]
        posts = [names("the HOKKIEN MEE CLUB"), text("Hokkien Mee Club", "Shiok Hokkien Mee"),
                 text("Shiok Hokkien Mee"), text("Hokkien Mee Club")]
        got = stall_names.consolidate_stalls(posts, "500 CLEMENCEAU AVENUE NORTH", chains=["Shiok Hokkien Mee"])
        self.assertEqual([(s["name"], s["count"]) for s in got], [("Hokkien Mee Club", 3)])

    def test_a_chain_read_off_a_sign_here_is_kept(self):
        text = lambda *ns: [{"name": n, "source": "text"} for n in ns]
        posts = [names("the HOKKIEN MEE CLUB"), names("the HOKKIEN MEE CLUB"),
                 names("SHIOK HOKKIEN MEE"), text("Shiok Hokkien Mee")]
        got = stall_names.consolidate_stalls(posts, "X", chains=["Shiok Hokkien Mee"])
        self.assertEqual(len(got), 2)

    def test_a_chain_with_no_sign_evidence_anywhere_is_kept(self):
        text = lambda *ns: [{"name": n, "source": "text"} for n in ns]
        got = stall_names.consolidate_stalls([text("Shiok Hokkien Mee")], "X", chains=["Shiok Hokkien Mee"])
        self.assertEqual(got, [{"name": "Shiok Hokkien Mee", "count": 1}])

    def test_extra_stalls_need_two_posts_and_at_most_three_are_shown(self):
        posts = [names("A One"), names("A One"), names("B Two"), names("B Two"),
                 names("C Three"), names("C Three"), names("D Four"), names("D Four"),
                 names("E Five")]
        got = stall_names.consolidate_stalls(posts, "X")
        self.assertEqual(len(got), 3)
        only_once = stall_names.consolidate_stalls([names("A One"), names("B Two")], "X")
        self.assertEqual(len(only_once), 1)  # the top stall only; B has one post

    def test_chinese_only_name_keeps_its_own_group_and_all_caps_is_title_cased(self):
        got = stall_names.consolidate_stalls([names("何記"), names("何記"), names("SHIOK HOKKIEN MEE"),
                                              names("SHIOK HOKKIEN MEE")], "X")
        self.assertEqual({s["name"] for s in got}, {"何記", "Shiok Hokkien Mee"})

    def test_no_names_gives_no_stalls(self):
        self.assertEqual(stall_names.consolidate_stalls([[], []], "X"), [])


class SiteTests(unittest.TestCase):
    def test_build_site_adds_stalls_to_full_and_slim_data(self):
        from site_builder import build_site
        post = make_post("so good", post_id="7")
        item = {"post": post, "lat": 1.3, "lng": 103.8, "query": "q",
                "address": "80 CIRCUIT ROAD CIRCUIT ROAD MARKET AND FOOD CENTRE SINGAPORE 370080"}
        html, full = build_site([item], 1, {post.key: names("Chuan Hokkien Mee")})
        self.assertEqual(full["locations"][0]["stalls"], [{"name": "Chuan Hokkien Mee", "count": 1}])
        self.assertIn("Chuan Hokkien Mee", html)
        _, bare = build_site([item], 1)
        self.assertEqual(bare["locations"][0]["stalls"], [])


class PostalTests(unittest.TestCase):
    def resp(self, infos, status=200):
        return SimpleNamespace(status_code=status, json=lambda: {"GeocodeInfo": infos})

    def info(self, postal, lat, lng):
        return {"POSTALCODE": postal, "LATITUDE": str(lat), "LONGITUDE": str(lng)}

    def test_nearest_building_wins_and_result_is_cached(self):
        from geocoding import postal_for
        calls = []

        def get(*a, **k):
            calls.append(1)
            return self.resp([self.info("530206", 1.3584, 103.8861), self.info("530209", 1.35908, 103.8861)])

        cache = {}
        self.assertEqual(postal_for(1.3589714, 103.8861271, "t", cache, get=get), "530209")
        self.assertEqual(postal_for(1.3589714, 103.8861271, "t", cache, get=get), "530209")
        self.assertEqual(len(calls), 1)

    def test_no_building_is_cached_as_a_miss_but_an_error_is_not(self):
        from geocoding import postal_for
        cache = {}
        self.assertIsNone(postal_for(1.3, 103.8, "t", cache, get=lambda *a, **k: self.resp([])))
        self.assertIn("1.300000,103.800000", cache)
        cache = {}
        self.assertIsNone(postal_for(1.3, 103.8, "t", cache, get=lambda *a, **k: self.resp([], 500)))
        self.assertEqual(cache, {})

    def test_build_site_uses_address_postal_else_lookup(self):
        from site_builder import build_site
        from places import coord_key
        a = {"post": make_post("x", post_id="1"), "lat": 1.3, "lng": 103.8, "query": "q",
             "address": "80 CIRCUIT ROAD SINGAPORE 370080"}
        b = {"post": make_post("y", post_id="2"), "lat": 1.4, "lng": 103.9, "query": "q",
             "address": "Kovan 209 Market & Food Centre, 209, Hougang Street 21"}
        _, full = build_site([a, b], 2, None, {coord_key(1.4, 103.9): "530209", coord_key(1.3, 103.8): "999999"})
        by = {l["address"]: l["postal"] for l in full["locations"]}
        self.assertEqual(by["80 CIRCUIT ROAD SINGAPORE 370080"], "370080")
        self.assertEqual(by["Kovan 209 Market & Food Centre, 209, Hougang Street 21"], "530209")


class ChainTests(unittest.TestCase):
    def test_chain_spellings_are_recognised(self):
        chains = ["Shiok Hokkien Mee"]
        for n in ["SHIOK HOKKIEN MEE", "Shiok Hokkien Mee", "shiok hokkien mie"]:
            self.assertTrue(stall_names.is_chain(n, chains), n)
        for n in ["Ah Ong Hokkien Mee", "Shiok Seafood Kitchen", "何記"]:
            self.assertFalse(stall_names.is_chain(n, chains), n)

    def test_chain_sign_names_cannot_choose_a_place_but_stay_recorded(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump([
                {"post_key": "1", "names": [{"name": "SHIOK HOKKIEN MEE", "source": "sign"}]},
                {"post_key": "2", "names": [{"name": "Ah Ong", "source": "sign"},
                                            {"name": "Shiok Hokkien Mee", "source": "sign"}]}], f)
        self.addCleanup(os.unlink, f.name)
        self.assertEqual(stall_names.sign_names_by_post(f.name, ["Shiok Hokkien Mee"]),
                         {"2": ["Ah Ong"]})
        self.assertEqual(set(stall_names.sign_names_by_post(f.name)), {"1", "2"})

    def test_shiok_is_a_listed_chain(self):
        self.assertTrue(stall_names.is_chain("Shiok Hokkien Mee", stall_names.load_chains()))


class CandidateTests(unittest.TestCase):
    def test_sign_name_never_outranks_explicit_data(self):
        post = make_post("so good", location="Golden Mile Food Centre",
                         comments=["It is at Blk 152 Serangoon North Ave 2"])
        got = extract_candidates(post, ["Shiok Hokkien Mee"])
        sign = next(c for c in got if c.text == "Shiok Hokkien Mee")
        self.assertEqual((sign.tier, sign.source), ("inferred", SOURCE_SIGN))
        order = [c.text for c in got]
        self.assertEqual(order[-1], "Shiok Hokkien Mee")
        self.assertLess(order.index("Golden Mile Food Centre"), order.index("Shiok Hokkien Mee"))

    def test_sign_name_is_tried_before_text_guesses(self):
        post = make_post("Big Fat Boy HKM was good")
        order = [c.text for c in extract_candidates(post, ["Seng Huat"])]
        self.assertLess(order.index("Seng Huat"), order.index("Big Fat Boy Hokkien Mee"))

    def test_no_sign_names_changes_nothing(self):
        post = make_post("Shiok HKM was great", location="Golden Mile Food Centre")
        self.assertEqual(extract_candidates(post), extract_candidates(post, ()))


class ForeignSignImages(unittest.TestCase):
    """A post comparing two stalls puts the other stall's photo in this place's gallery."""

    def sign(self, name, image_id, confidence="high"):
        return {"name": name, "source": "sign", "image_id": image_id, "confidence": confidence}

    def test_other_stalls_sign_is_dropped(self):
        names = [self.sign("AH ONG", "p_1"), self.sign("COME DAILY", "p_3")]
        self.assertEqual(stall_names.foreign_sign_images(names, {"ahong"}, {"comedaily", "ahong"}), {"p_3"})

    def test_a_post_about_only_the_other_stall_keeps_its_photo(self):
        names = [self.sign("COME DAILY", "p_3")]
        self.assertEqual(stall_names.foreign_sign_images(names, {"ahong"}, {"comedaily"}), set())

    def test_same_stall_under_another_spelling_stays(self):
        names = [self.sign("FUNG YI DELIGHTS", "p_2")]
        self.assertEqual(stall_names.foreign_sign_images(names, {"fungyi"}, {"fungyidelights"}), set())

    def test_unknown_or_unsure_signs_stay(self):
        names = [self.sign("MUSHROOM", "p_1"), self.sign("COME DAILY", "p_2", "medium")]
        self.assertEqual(stall_names.foreign_sign_images(names, {"ahong"}, {"comedaily"}), set())

    def test_text_mentions_are_not_photos(self):
        names = [{"name": "Come Daily", "source": "text"}]
        self.assertEqual(stall_names.foreign_sign_images(names, {"ahong"}, {"comedaily"}), set())


class SignboardNamedAfterABlock(unittest.TestCase):
    """A stall whose sign says "618 HOKKIEN MEE" is not an address."""

    def sign(self, name, confidence="high"):
        return [{"name": name, "source": "sign", "image_id": "x_0", "confidence": confidence}]

    def stalls(self, names_per_post, address="618 YISHUN RING ROAD SINGAPORE 760618"):
        return [s["name"] for s in stall_names.consolidate_stalls(names_per_post, address)]

    def test_numbered_sign_is_a_stall(self):
        self.assertEqual(self.stalls([self.sign("618 HOKKIEN MEE")] * 2), ["618 Hokkien Mee"])

    def test_numbered_name_in_a_post_is_still_an_address(self):
        text = [{"name": "618 Yishun", "source": "text"}]
        self.assertEqual(self.stalls([text, text]), [])

    def test_unsure_numbered_sign_is_still_dropped(self):
        self.assertEqual(self.stalls([self.sign("618 HOKKIEN MEE", "medium")]), [])

    def test_a_bare_number_is_not_a_name(self):
        self.assertEqual(self.stalls([self.sign("69")], "69 BEDOK SOUTH AVENUE 3 SINGAPORE 460069"), [])

    def test_sign_naming_the_dish_beats_the_market_name(self):
        address = "17 UPPER BOON KENG ROAD UPPER BOON KENG MARKET AND FOOD CENTRE SINGAPORE 380017"
        posts = [self.sign("BOON KENG FRIED HOKKIEN PRAWN MEE"), self.sign("Boon Keng / 文庆"),
                 self.sign("BOON KENG / 文庆"), [{"name": "Golden Mile", "source": "text"}]]
        shown = self.stalls(posts, address)
        self.assertEqual(len(shown), 1)
        self.assertIn("boon keng", shown[0].casefold())

    def test_market_signboard_alone_is_still_a_venue(self):
        address = "17 UPPER BOON KENG ROAD UPPER BOON KENG MARKET AND FOOD CENTRE SINGAPORE 380017"
        self.assertEqual(self.stalls([self.sign("Upper Boon Keng Market")], address), [])


if __name__ == "__main__":
    unittest.main()
