"""Geocoding: resolve place-name candidates to coordinates.

Talks to OneMap (primary, Singapore-specific) and Nominatim/OpenStreetMap
(fallback), with an on-disk cache so repeat runs make no network calls for
queries already answered. All network and cache I/O lives here.
"""

import json
import os
import re
import sys
import time

import requests

from locations import clean_query, extract_candidate_tiers

GEOCODE_CACHE = "output/geocode_cache.json"

ONEMAP_AUTH_URL = "https://www.onemap.gov.sg/api/auth/post/getToken"
ONEMAP_SEARCH_URL = "https://www.onemap.gov.sg/api/common/elastic/search"
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"

# Singapore bounding box — reject results outside this
SG_LAT_MIN, SG_LAT_MAX = 1.15, 1.47
SG_LNG_MIN, SG_LNG_MAX = 103.60, 104.05


# ---------------------------------------------------------------------------
# OneMap helpers
# ---------------------------------------------------------------------------
def get_onemap_token():
    """Authenticate with OneMap using credentials from secrets/secrets.py."""
    # Import credentials from secrets/secrets.py
    secrets_path = os.path.join(os.path.dirname(__file__), '..', 'secrets', 'secrets.py')
    secrets_path = os.path.abspath(secrets_path)
    if not os.path.exists(secrets_path):
        print(f"Error: {secrets_path} not found.")
        print("Create secrets/secrets.py with:")
        print('  onemap = {')
        print('      "email": "your_email@example.com","')
        print('      "password": "your_password"')
        print('  }')
        print()
        print("Register free at https://www.onemap.gov.sg/apidocs/register")
        sys.exit(1)

    import importlib.util
    spec = importlib.util.spec_from_file_location("secrets", secrets_path)
    secrets_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(secrets_mod)

    creds = getattr(secrets_mod, 'onemap', None)
    if not creds or not creds.get('email') or not creds.get('password'):
        print("Error: secrets/secrets.py must contain an 'onemap' dict with 'email' and 'password'.")
        sys.exit(1)

    resp = requests.post(
        ONEMAP_AUTH_URL,
        json={"email": creds['email'], "password": creds['password']},
        timeout=15,
    )
    if resp.status_code != 200:
        print(f"Error: OneMap auth failed (HTTP {resp.status_code}): {resp.text}")
        sys.exit(1)

    data = resp.json()
    token = data.get("access_token", "")
    if not token:
        print(f"Error: No access_token in response: {data}")
        sys.exit(1)

    return token


def onemap_search(query, token):
    """Search OneMap for a location string. Returns (lat, lng, address) or None."""
    try:
        resp = requests.get(
            ONEMAP_SEARCH_URL,
            params={
                "searchVal": query,
                "returnGeom": "Y",
                "getAddrDetails": "Y",
                "pageNum": 1,
            },
            headers={"Authorization": token},
            timeout=10,
        )
        if resp.status_code != 200:
            return None

        data = resp.json()
        results = data.get("results", [])
        if not results:
            return None

        top = results[0]
        lat = float(top.get("LATITUDE", 0))
        lng = float(top.get("LONGITUDE") or top.get("LONGTITUDE", 0))
        address = top.get("ADDRESS", "")

        # Reject results outside Singapore
        if not (SG_LAT_MIN <= lat <= SG_LAT_MAX and SG_LNG_MIN <= lng <= SG_LNG_MAX):
            return None

        return (lat, lng, address)

    except Exception as e:
        print(f"    OneMap error for '{query}': {e}")
        return None


def nominatim_search(query):
    """Search Nominatim (OpenStreetMap) for a location. Returns (lat, lng, address) or None.

    Nominatim knows POIs, restaurants, hawker centres etc. that OneMap may not.
    Free with 1 request/second rate limit.
    """
    try:
        resp = requests.get(
            NOMINATIM_SEARCH_URL,
            params={
                "q": query,
                "format": "json",
                "countrycodes": "sg",
                "limit": 1,
                "addressdetails": 1,
            },
            headers={"User-Agent": "hokkien-mee-mapper/1.0"},
            timeout=10,
        )
        if resp.status_code != 200:
            return None

        results = resp.json()
        if not results:
            return None

        top = results[0]
        lat = float(top.get("lat", 0))
        lng = float(top.get("lon", 0))
        address = top.get("display_name", "")

        # Reject results outside Singapore
        if not (SG_LAT_MIN <= lat <= SG_LAT_MAX and SG_LNG_MIN <= lng <= SG_LNG_MAX):
            return None

        # Shorten display_name: take first 2-3 parts before "Singapore"
        parts = [p.strip() for p in address.split(",")]
        short_parts = []
        for p in parts:
            if p.lower().startswith("singapore"):
                break
            short_parts.append(p)
        address = ", ".join(short_parts[:3]) if short_parts else address

        return (lat, lng, address)

    except Exception as e:
        print(f"    Nominatim error for '{query}': {e}")
        return None




# ---------------------------------------------------------------------------
# Geocoding with cache
# ---------------------------------------------------------------------------
def load_cache():
    """Load geocode cache from disk."""
    if os.path.exists(GEOCODE_CACHE):
        try:
            with open(GEOCODE_CACHE, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            pass
    return {}


def save_cache(cache):
    """Save geocode cache to disk."""
    with open(GEOCODE_CACHE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)


_NON_FOOD_RE = re.compile(
    r'\b(?:school|preschool|pre-school|sparkletots|childcare|child\s+care|'
    r'kindergarten|interchange|bus\s+terminal|'
    r'industrial\s+estate|industrial\s+park|logistics|warehouse|'
    r'cinema|cineplex|theatre|theater|'
    r'hostel|hotel|post\s+office|causeway)\b',
    re.I,
)
_FOOD_RE = re.compile(
    r'\b(?:market|food\s+cent(?:re|er)|hawker|food\s+court|foodcourt|'
    r'kopitiam|food\s+village|eating\s+house|food\s+house|'
    r'makan\s+place|canteen|food\s+republic|complex)\b',
    re.I,
)


def is_food_venue(address, query):
    """Return True if the geocoded address is an appropriate food venue.

    Always rejects known non-food venue types (schools, interchanges, etc.).
    For named-venue queries (no leading digit), also requires food keywords.
    Address/postal-code queries (leading digit) only need the blocklist check.
    """
    if _NON_FOOD_RE.search(address):
        return False
    if not re.match(r'^\d', query.strip()) and not _FOOD_RE.search(address):
        return False
    return True


def clean_stale_cache(cache):
    """Null out existing cache entries that fail the food-venue check."""
    cleaned = 0
    for key, value in cache.items():
        if value is None:
            continue
        if ':' not in key:
            continue
        _, query = key.split(':', 1)
        if not is_food_venue(value.get('address', ''), query):
            cache[key] = None
            cleaned += 1
    if cleaned:
        print(f"Invalidated {cleaned} stale cache entries that weren't food venues")


def _lookup(provider, query, search, cache, sleep, pause):
    """One cached geocoder lookup. Returns (lat, lng, address) or None.

    Misses, and hits that are not food venues, are cached as None so the same
    query is never sent twice. Cache keys keep the "provider:query" format.
    """
    key = f"{provider}:{query.strip().lower()}"
    if key in cache:
        cached = cache[key]
        return None if cached is None else (cached["lat"], cached["lng"], cached["address"])

    result = search(query)
    sleep(pause)
    if result and is_food_venue(result[2], query):
        lat, lng, address = result
        cache[key] = {"lat": lat, "lng": lng, "address": address}
        return result
    cache[key] = None
    return None


def geocode_candidates(
    candidates, token, cache, *, onemap=None, nominatim=None, sleep=time.sleep
):
    """Resolve place-name candidates. Returns (lat, lng, candidate, address) or None.

    OneMap is tried first (best for addresses, postal codes, building names),
    then Nominatim (best for POIs, stall names, businesses).

    The geocoders and `sleep` are parameters so tests can pass fakes; real
    callers leave them as None and get the real ones.
    """
    onemap = onemap or onemap_search
    nominatim = nominatim or nominatim_search

    # (candidate, query variation) pairs, in candidate order
    all_queries = [(c, q) for c in candidates for q in clean_query(c)]

    providers = [
        ("onemap", lambda q: onemap(q, token), 0.3),
        ("nominatim", nominatim, 1.1),  # Nominatim requires 1 req/sec
    ]
    for provider, search, pause in providers:
        for original, query in all_queries:
            hit = _lookup(provider, query, search, cache, sleep, pause)
            if hit:
                return (hit[0], hit[1], original, hit[2])
    return None


def geocode_tiers(tiers, token, cache, **injected):
    """Geocode (explicit, inferred) candidate tiers; explicit always goes first.

    Each tier is searched with geocode_candidates (OneMap across the whole
    tier, then Nominatim). Inferred guesses are only tried once every
    explicit candidate has failed on both geocoders, so a guess can add
    coverage but never displace explicit data.
    """
    for tier in tiers:
        if tier:
            result = geocode_candidates(tier, token, cache, **injected)
            if result:
                return result
    return None


def geocode_post(post, token, cache):
    """Try to geocode a post. Returns (lat, lng, matched_query, address) or None."""
    return geocode_tiers(extract_candidate_tiers(post), token, cache)
