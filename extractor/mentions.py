"""Per-post record of what the location pipeline decided.

One Mention per post, including posts that yielded nothing. Persisting the
outcome (and *why* it failed) makes the pipeline observable: you can diff
runs, count failures by cause, and join posts to places by `place_id`.
"""

import json
from dataclasses import asdict, dataclass
from typing import Iterable, Optional, Sequence, Tuple

from places import place_id

RESOLVED = "resolved"  # a candidate geocoded to a food venue
UNRESOLVED = "unresolved"  # candidates existed but none geocoded
NO_CANDIDATES = "no_candidates"  # nothing in the post looked like a place


@dataclass(frozen=True)
class Mention:
    post_key: str
    status: str
    candidates: Tuple[str, ...]
    matched_query: Optional[str] = None
    address: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    place_id: Optional[str] = None


def build_mention(
    post_key: str,
    candidates: Sequence[str],
    result: Optional[Tuple[float, float, str, str]],
) -> Mention:
    """Combine extraction and geocoding outcomes into a Mention.

    `result` is geocode_post's (lat, lng, query, address) or None.
    """
    candidates = tuple(candidates)
    if not candidates:
        return Mention(post_key, NO_CANDIDATES, candidates)
    if result is None:
        return Mention(post_key, UNRESOLVED, candidates)
    lat, lng, query, address = result
    return Mention(
        post_key, RESOLVED, candidates, query, address, lat, lng, place_id(address)
    )


def write_mentions(path: str, mentions: Iterable[Mention]) -> None:
    """Write mentions as JSON Lines: one record per line, stable key order,
    so a re-run produces a minimal, reviewable diff."""
    with open(path, "w", encoding="utf-8") as f:
        for m in mentions:
            f.write(json.dumps(asdict(m), ensure_ascii=False, sort_keys=True) + "\n")


def read_mentions(path: str):
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            d["candidates"] = tuple(d["candidates"])
            yield Mention(**d)
