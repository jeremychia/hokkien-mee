"""Shared builders so tests construct typed Posts the same way production does."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "extractor"))

from posts import Post, parse_post  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")

# parse_post needs a scrape time; tests that don't care use this one.
EXTRACTED_AT = "2026-02-18T10:00:00.000Z"


def make_post(text="", location="", comments=(), author="", **raw_fields) -> Post:
    """A Post built through parse_post, from the raw shape the scraper writes.

    `comments` may be strings (anonymous commenters) or raw comment dicts.
    """
    raw = {
        "extracted_at": EXTRACTED_AT,
        "text": text,
        "location": location,
        "author": author,
        "comments": [c if isinstance(c, dict) else {"text": c} for c in comments],
    }
    raw.update(raw_fields)
    return parse_post(raw)


def load_fixture_posts():
    """The frozen 442-post sample as typed Posts."""
    with open(os.path.join(FIXTURES, "posts_sample.json"), encoding="utf-8") as f:
        return [parse_post(dict(raw, extracted_at=EXTRACTED_AT)) for raw in json.load(f)]
