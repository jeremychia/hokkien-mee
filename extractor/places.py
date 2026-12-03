"""Identity of a place on the map.

A place is identified by its geocoded address. The ID is a short hash so it
is stable across runs and safe to use in URLs and as a join key between the
per-post mentions file and the map data.
"""

import hashlib
import json
import os


def place_id(address: str) -> str:
    """Stable 8-hex-digit ID for a geocoded address (case-insensitive)."""
    return hashlib.sha256(address.lower().encode("utf-8")).hexdigest()[:8]


def coord_key(lat: float, lng: float) -> str:
    """Grouping key for 'the same physical place' (6 d.p. is ~0.1 m)."""
    return f"{lat:.6f},{lng:.6f}"


def canonical_addresses(points) -> dict:
    """Map coord_key -> one canonical address, from (lat, lng, address) points.

    Geocoders can return different spellings for the same coordinates
    (OneMap vs Nominatim). Sameness is defined by coordinates, so pick the
    alphabetically-first spelling: deterministic, unlike 'first one seen',
    which would change a place's ID whenever post order changed.
    """
    spellings = {}
    for lat, lng, address in points:
        spellings.setdefault(coord_key(lat, lng), set()).add(address)
    return {key: min(addresses) for key, addresses in spellings.items()}


def load_same_place() -> list:
    """Groups of addresses that are really one place, from "same_place" in
    location_overrides.json: [{"name", "addresses": [target, other, ...]}]."""
    path = os.path.join(os.path.dirname(__file__), "location_overrides.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("same_place", [])


def same_place_moves(points, groups):
    """Which pins fold into which: (moves, missing).

    `points` are (lat, lng, address) for every geocoded post. Each group lists
    addresses of ONE real place (a stall pinned twice: once by street address, once
    by its food centre's name, once by a misread address). Every address in a group
    moves onto the first. Addresses are the canonical ones shown on the map, matched
    case-insensitively.

    `moves` maps coord_key -> (lat, lng, address) of the place to use instead.
    `missing` lists group addresses no post resolved to (a stale entry, or a
    typo), so a bad override is reported instead of silently doing nothing.
    """
    points = list(points)
    canonical = canonical_addresses(points)
    where = {}  # canonical address (lower) -> (lat, lng, canonical address)
    for lat, lng, _ in points:
        key = coord_key(lat, lng)
        where.setdefault(canonical[key].lower(), (lat, lng, canonical[key]))
    moves, missing = {}, []
    for group in groups:
        target = where.get(group["addresses"][0].lower())
        if target is None:
            missing.append(group["addresses"][0])
            continue
        for address in group["addresses"][1:]:
            other = where.get(address.lower())
            if other is None:
                missing.append(address)
            elif other != target:
                moves[coord_key(other[0], other[1])] = target
    return moves, missing
