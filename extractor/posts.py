"""Typed domain model for scraped Facebook posts.

The scraper stores what Facebook *displayed*: relative ages ("4d"), prose
reaction labels ("8 reactions; see who reacted to this"), and sometimes no
post ID. This module is the single boundary where that raw shape is parsed
into precise types. Everything downstream should consume `Post`, never the
raw dicts, so no other module needs its own regex for these fields.

The raw JSON on disk is never modified; parsing is a pure function of it.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

# Facebook short labels ("4d") and long labels ("4 days ago").
_UNIT_SECONDS = {
    "m": ("minute", 60),
    "h": ("hour", 3600),
    "d": ("day", 86400),
    "w": ("week", 7 * 86400),
}
_SHORT_AGE_RE = re.compile(r"^(\d+)\s*(m|h|d|w)$", re.I)
_LONG_AGE_RE = re.compile(
    r"^(?:(\d+)|an?|about an?)\s+(minute|hour|day|week)s?\s+ago$", re.I
)
_LONG_UNIT = {"minute": "m", "hour": "h", "day": "d", "week": "w"}
_REACTION_COUNT_RE = re.compile(r"^(\d+)\s+reactions?\b")


def parse_timestamp(value: str) -> datetime:
    """Parse an ISO-8601 string, accepting both '...Z' and '+00:00' forms."""
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse_relative_age(label: str) -> Optional[Tuple[timedelta, str]]:
    """Parse a relative age label into (age, precision).

    Returns None when the label is empty or unrecognised. `precision` names
    the unit Facebook rounded to: "2w" means somewhere in a one-week window,
    so callers should not treat the result as exact.
    """
    label = (label or "").strip()
    m = _SHORT_AGE_RE.match(label)
    if m:
        unit = m.group(2).lower()
        n = int(m.group(1))
    else:
        m = _LONG_AGE_RE.match(label)
        if not m:
            return None
        unit = _LONG_UNIT[m.group(2).lower()]
        n = int(m.group(1)) if m.group(1) else 1
    name, seconds = _UNIT_SECONDS[unit]
    return timedelta(seconds=n * seconds), name


def parse_reaction_count(label: str) -> Optional[int]:
    """Number of reactions, or None if the label doesn't state one.

    "" means Facebook showed no reactions -> 0.
    "Change Like reaction" is the button shown when the *scraping account*
    reacted: at least one reaction exists but the count is unknown -> None.
    """
    label = (label or "").strip()
    if not label:
        return 0
    m = _REACTION_COUNT_RE.match(label)
    return int(m.group(1)) if m else None


# The scraper captures a comment's age label ("4w", "1d") as the start of the
# comment's text; 34% of real comments begin with one. Lowercase unit, and it
# must be a whole token, so "5D noodles" and "4 weeks ago" are left alone.
_LEADING_AGE_RE = re.compile(r"^\s*\d{1,2}[mhdwy](?:\s+|$)")


def strip_leading_age(text: str) -> str:
    """Remove a leaked relative-age label from the start of comment text."""
    return _LEADING_AGE_RE.sub("", text or "", count=1)


# Facebook role badges the scraper captured as the start of comment text
# (171 "Rising contributor" in the existing data). These are exact phrases as
# Facebook renders them, so a real sentence is very unlikely to match.
_BADGE_RE = re.compile(
    r"^(?:(?:Rising|Top|All-star) contributor|Rising [Ss]tar|New member|Group expert)(?:\s+|$)"
)
_AUTHOR_BADGE_RE = re.compile(r"^Author(?:\s+|$)")


def strip_leading_badges(text: str, is_post_author: bool = False) -> str:
    """Remove leaked role badges from the start of comment text.

    "Author" marks a reply by the post's own author, but it is also an
    ordinary word, so it is removed only when the commenter really is the
    post's author (`is_post_author`).
    """
    text = text or ""
    if is_post_author:
        text = _AUTHOR_BADGE_RE.sub("", text, count=1)
    return _BADGE_RE.sub("", text, count=1)


def clean_comment_text(raw_comment: dict, post_author: str = "") -> str:
    """Comment text as the person wrote it: age label, then badges, removed.

    The one place this order is defined; parsing and location extraction both
    call it so they can never disagree about what a comment says.
    """
    is_author = bool(post_author) and raw_comment.get("author", "") == post_author
    return strip_leading_badges(
        strip_leading_age(raw_comment.get("text", "")), is_post_author=is_author
    )


def make_post_key(raw: dict) -> str:
    """A stable, unique identifier for a raw post.

    Uses Facebook's post_id when present. A handful of posts (shared links,
    story.php permalinks) lack one, so fall back to a hash of author + the
    start of the text. Prefixed so the two kinds can never collide.
    """
    post_id = (raw.get("post_id") or "").strip()
    if post_id:
        return post_id
    basis = f"{raw.get('author', '')}\n{(raw.get('text') or '')[:100]}"
    return "h_" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class Comment:
    author: str
    author_link: str
    text: str
    images: Tuple[str, ...]
    created_at: Optional[datetime] = None  # estimated from the age label; see parse_comment
    created_precision: Optional[str] = None  # "minute" | "hour" | "day" | "week"


@dataclass(frozen=True)
class Post:
    key: str  # always present and unique; see make_post_key
    post_id: str  # Facebook's ID; "" when the scraper couldn't find one
    author: str
    author_link: str
    text: str
    checkin: str  # the Facebook check-in place name, "" if none
    images: Tuple[str, ...]
    comments: Tuple[Comment, ...]
    reaction_count: Optional[int]  # None = unknown (see parse_reaction_count)
    post_link: str
    age_label: str  # Facebook's relative age as displayed ("4d"); goes stale, see created_at
    extracted_at: datetime
    created_at: Optional[datetime]  # estimated; accurate only to `created_precision`
    created_precision: Optional[str]  # "minute" | "hour" | "day" | "week"


def parse_comment(raw: dict, post_author: str = "",
                  extracted_at: Optional[datetime] = None) -> Comment:
    """`extracted_at` is when the post was scraped: the comment's relative age
    ("2 weeks ago") is only true at that moment, so it dates the comment."""
    age = parse_relative_age(raw.get("timestamp", "")) if extracted_at else None
    return Comment(
        author=raw.get("author", ""),
        author_link=raw.get("author_link", ""),
        text=clean_comment_text(raw, post_author),
        images=tuple(raw.get("images", [])),
        created_at=extracted_at - age[0] if age else None,
        created_precision=age[1] if age else None,
    )


def parse_post(raw: dict) -> Post:
    extracted_at = parse_timestamp(raw["extracted_at"])
    age = parse_relative_age(raw.get("timestamp", ""))
    created_at, precision = (None, None)
    if age:
        # Anchor to THIS post's scrape time, not the file's: relative ages
        # are only true at the moment they were scraped.
        created_at, precision = extracted_at - age[0], age[1]
    return Post(
        key=make_post_key(raw),
        post_id=raw.get("post_id", ""),
        author=raw.get("author", ""),
        author_link=raw.get("author_link", ""),
        text=raw.get("text", ""),
        checkin=raw.get("location", ""),
        images=tuple(raw.get("images", [])),
        comments=tuple(
            parse_comment(c, raw.get("author", ""), extracted_at)
            for c in raw.get("comments", [])
        ),
        reaction_count=parse_reaction_count(raw.get("reactions", "")),
        post_link=raw.get("post_link", ""),
        age_label=raw.get("timestamp", ""),
        extracted_at=extracted_at,
        created_at=created_at,
        created_precision=precision,
    )


def load_posts(path: str) -> List[Post]:
    """Load and parse the raw scrape file. The file itself is left untouched."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    raw_posts = data.get("posts", data) if isinstance(data, dict) else data
    return [parse_post(p) for p in raw_posts]
