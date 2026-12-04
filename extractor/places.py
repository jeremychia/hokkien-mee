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


def load_post_overrides() -> tuple:
    """Per-post fixes from location_overrides.json: (post_places, excluded_posts).

    post_places: [{"post", "address", "names"?, "note"}] pins one post to the place
    whose address contains `address`; `names`, when given, replaces the stall names
    read from that post (see stall_names.load_stall_names).
    excluded_posts: [{"post", "note"}] keeps a post off the map.
    """
    path = os.path.join(os.path.dirname(__file__), "location_overrides.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data.get("post_places", []), data.get("excluded_posts", [])


def apply_post_overrides(geocoded, mentions, posts, post_places, excluded, geocode=None):
    """Pin or drop individual posts: (geocoded, mentions, problems).

    A comparison post ("on par with Hokkien Mee Club at Newton") or a post about
    the map itself can geocode to a place it is not about, and no spelling fix
    reaches it. `geocoded` is the list of {"post", "lat", "lng", "query",
    "address"}; `mentions` are the per-post decisions; `posts` are all the Posts.

    An excluded post leaves the map and its mention becomes EXCLUDED. A pinned
    post moves to the place that another geocoded post resolved to and whose
    address contains the override's `address` (case-insensitive); that place must be
    unambiguous. A post that geocoded nowhere is pinned too. An override with a
    `query` instead of an address is geocoded with `geocode(query)` -> (lat, lng,
    address) or None, for a place no other post resolved to (a stall that moved). `problems` lists the
    overrides that matched nothing, so a stale or mistyped one is reported.
    """
    from dataclasses import replace
    from mentions import EXCLUDED, RESOLVED

    problems = []
    by_key = {p.key: p for p in posts}
    drop = {e["post"] for e in excluded}
    for key in drop - set(by_key):
        problems.append(f"excluded_posts: no post {key!r}")
    pins = {e["post"]: e for e in post_places}
    for key in set(pins) - set(by_key):
        problems.append(f"post_places: no post {key!r}")

    def place_for(piece, query=None):
        if query:
            hit = geocode(query) if geocode else None
            if not hit:
                problems.append(f"post_places: {query!r} did not geocode")
            return hit
        found = {(g["lat"], g["lng"], g["address"]) for g in geocoded
                 if g["post"].key not in pins and g["post"].key not in drop
                 and piece.lower() in g["address"].lower()}
        places = {coord_key(lat, lng): (lat, lng, address) for lat, lng, address in found}
        if len(places) != 1:
            problems.append(f"post_places: {piece!r} matches {len(places)} places, expected 1")
            return None
        return next(iter(places.values()))

    targets = {key: place_for(e.get("address"), e.get("query")) for key, e in pins.items() if key in by_key}
    out = []
    for g in geocoded:
        key = g["post"].key
        if key in drop:
            continue
        target = targets.get(key)
        out.append({**g, "lat": target[0], "lng": target[1], "address": target[2], "query": "override"}
                   if target else g)
    placed = {g["post"].key for g in geocoded}
    for key, target in targets.items():
        if target and key not in placed:
            out.append({"post": by_key[key], "lat": target[0], "lng": target[1],
                        "query": "override", "address": target[2]})

    new_mentions = []
    for m in mentions:
        target = targets.get(m.post_key)
        if m.post_key in drop:
            m = replace(m, status=EXCLUDED, matched_query=None, address=None, lat=None, lng=None,
                        place_id=None, source=None)
        elif target:
            m = replace(m, status=RESOLVED, matched_query="override", address=target[2], lat=target[0],
                        lng=target[1], place_id=place_id(target[2]), source="override")
        new_mentions.append(m)
    return out, new_mentions, problems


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


def load_notices() -> list:
    """Warnings shown on a place: [{"address", "status", "text", "reported"?}].

    `address` is a case-insensitive piece of the place's address; `status` is
    "closed", "moved" or "moving" (see location_overrides.json "notices").
    """
    path = os.path.join(os.path.dirname(__file__), "location_overrides.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("notices", [])
