"""Identity of a place on the map.

A place is identified by its geocoded address. The ID is a short hash so it
is stable across runs and safe to use in URLs and as a join key between the
per-post mentions file and the map data.
"""

import hashlib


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
