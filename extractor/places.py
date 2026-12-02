"""Identity of a place on the map.

A place is identified by its geocoded address. The ID is a short hash so it
is stable across runs and safe to use in URLs and as a join key between the
per-post mentions file and the map data.
"""

import hashlib


def place_id(address: str) -> str:
    """Stable 8-hex-digit ID for a geocoded address (case-insensitive)."""
    return hashlib.sha256(address.lower().encode("utf-8")).hexdigest()[:8]
