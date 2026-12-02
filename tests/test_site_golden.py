"""Characterization test for build_site().

Pins what the site builder produces for a frozen set of posts so the move to
the typed Post model can prove it changed nothing the user can see. Each
fixture post is given a deterministic fake location; a few locations get two
address spellings to exercise the canonical-address choice.

Regenerate deliberately with:
    UPDATE_GOLDEN=1 python3 -m unittest tests.test_site_golden
"""
import hashlib
import json
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "extractor"))

import site_builder  # noqa: E402
from posts import make_post_key, parse_post  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "posts_sample.json")
GOLDEN = os.path.join(HERE, "fixtures", "site_golden.json")


_REACTIONS = [
    "",  # Facebook showed none
    "Change Like reaction",  # the scraping account reacted; count unknown
    "1 reaction; see who reacted to this",
    "8 reactions; see who reacted to this",
    "123 reactions; see who reacted to this",
]


def enrich(raw, h):
    """The committed fixture keeps only text/check-in/comments (no personal
    data), so give each post deterministic values for every other field the
    site displays, including the awkward cases."""
    post = dict(raw)
    post["post_id"] = "" if h % 11 == 0 else f"{100000 + h}"
    post["author"] = f"Author {h % 13}"
    post["post_link"] = f"https://example.invalid/p/{h}"
    post["timestamp"] = ["4d", "6h", "2w", "54m", ""][h % 5]
    post["extracted_at"] = "2026-02-18T10:00:00.000Z"
    post["reactions"] = _REACTIONS[h % len(_REACTIONS)]
    n_images = [0, 1, 3, 12][h % 4]  # 12 exceeds the per-post cap
    post["images"] = ["" if (h % 7 == 0 and j == 0) else f"https://cdn.invalid/{h}_{j}.jpg"
                      for j in range(n_images)]
    return post


def fake_geocoded(raw_posts):
    """One geocoded item per post, at one of 40 fake places (~2/3 of posts)."""
    out = []
    for raw in raw_posts:
        h = int(hashlib.sha1(make_post_key(raw).encode()).hexdigest()[:6], 16)
        if h % 3 == 0:
            continue  # unresolved post
        idx = h % 40
        spelling = "A" if (h // 40) % 2 == 0 or idx % 7 else "B"
        out.append({
            "post": parse_post(enrich(raw, h)),
            "lat": 1.30 + idx * 0.001,
            "lng": 103.80 + idx * 0.001,
            "query": f"q{idx}",
            "address": f"PLACE {idx} {spelling}",
        })
    return out


def summarise(full_data):
    """Compact but diff-friendly: one entry per location, posts hashed."""
    locs = {}
    for loc in full_data["locations"]:
        posts_blob = json.dumps(loc["posts"], sort_keys=True, ensure_ascii=False)
        locs[loc["id"]] = {
            "address": loc["address"],
            "lat": loc["lat"],
            "lng": loc["lng"],
            "sentiment": loc["sentiment"],
            "post_count": len(loc["posts"]),
            "posts_sha": hashlib.sha256(posts_blob.encode()).hexdigest()[:16],
        }
    meta = {k: v for k, v in full_data["meta"].items() if k != "generated_at"}
    return {"meta": meta, "order": [l["id"] for l in full_data["locations"]], "locations": locs}


class SiteGolden(unittest.TestCase):
    def test_site_matches_golden(self):
        with open(FIXTURE, encoding="utf-8") as f:
            raw_posts = json.load(f)
        site_builder._image_labels = {}  # don't depend on files outside tests/
        _, full = site_builder.build_site(fake_geocoded(raw_posts), len(raw_posts))
        actual = summarise(full)

        if os.environ.get("UPDATE_GOLDEN"):
            with open(GOLDEN, "w", encoding="utf-8") as f:
                json.dump(actual, f, ensure_ascii=False, indent=1, sort_keys=True)
            self.skipTest("golden file regenerated")

        with open(GOLDEN, encoding="utf-8") as f:
            expected = json.load(f)
        self.assertEqual(actual["meta"], expected["meta"])
        self.assertEqual(actual["order"], expected["order"])
        for pid, exp in expected["locations"].items():
            self.assertEqual(actual["locations"][pid], exp, f"location {pid} changed")


if __name__ == "__main__":
    unittest.main()
