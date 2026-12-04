"""Per-post record of what the location pipeline decided.

One Mention per post, including posts that yielded nothing. Persisting the
outcome (and *why* it failed) makes the pipeline observable: you can diff
runs, count failures by cause, and join posts to places by `place_id`.
"""

import json
from collections import Counter
from dataclasses import asdict, dataclass, replace
from typing import Iterable, Mapping, Optional, Sequence, Tuple

from places import canonical_addresses, coord_key, place_id

RESOLVED = "resolved"  # a candidate geocoded to a food venue
UNRESOLVED = "unresolved"  # candidates existed but none geocoded
NO_CANDIDATES = "no_candidates"  # nothing in the post looked like a place
EXCLUDED = "excluded"  # left off the map by "excluded_posts" in location_overrides.json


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
    # Where in the post `matched_query` came from: "text", "checkin",
    # "comment" or "guess" (see locations.SOURCE_*), or "override" when
    # "post_places" chose the place. None when unresolved, or for rows
    # written before provenance was recorded.
    source: Optional[str] = None


def build_mention(
    post_key: str,
    candidates: Sequence[str],
    result: Optional[Tuple[float, float, str, str]],
    sources: Optional[Mapping[str, str]] = None,
) -> Mention:
    """Combine extraction and geocoding outcomes into a Mention.

    `result` is geocode_tiers' (lat, lng, query, address) or None. `sources`
    maps each candidate string to where it came from; it is how the mention
    learns the origin of the query that matched.
    """
    candidates = tuple(candidates)
    if not candidates:
        return Mention(post_key, NO_CANDIDATES, candidates)
    if result is None:
        return Mention(post_key, UNRESOLVED, candidates)
    lat, lng, query, address = result
    return Mention(
        post_key, RESOLVED, candidates, query, address, lat, lng, place_id(address),
        source=(sources or {}).get(query),
    )


def with_canonical_places(mentions: Sequence[Mention]) -> list:
    """Rewrite resolved mentions to use the canonical address for their
    coordinates, so place_id agrees with the map's grouping."""
    canonical = canonical_addresses(
        (m.lat, m.lng, m.address) for m in mentions if m.status == RESOLVED
    )
    out = []
    for m in mentions:
        if m.status == RESOLVED:
            address = canonical[coord_key(m.lat, m.lng)]
            m = replace(m, address=address, place_id=place_id(address))
        out.append(m)
    return out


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


def count_by_source(mentions: Iterable[Mention]) -> Counter:
    """How many resolved posts each part of a post resolved: text, checkin,
    comment or guess ("unknown" for rows with no provenance)."""
    return Counter((m.source or "unknown") for m in mentions if m.status == RESOLVED)
