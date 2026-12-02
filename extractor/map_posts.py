"""Geocode extracted posts and generate an interactive map.

Extracts location information from post text and the `location` field,
geocodes via OneMap API (with Nominatim/OpenStreetMap fallback),
and renders an interactive Leaflet map from a custom HTML template.

Usage:
    python extractor/map_posts.py

Requires:
    - OneMap API credentials in secrets/secrets.py
    - Register free at https://www.onemap.gov.sg/apidocs/register

Output:
    docs/index.html               - interactive map (GitHub Pages)
    output/geocode_cache.json     - cached geocoding results (reused across runs)
"""

import hashlib
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone

import requests

from locations import clean_query, extract_location_candidates

# ---------------------------------------------------------------------------
# Location Override System
# ---------------------------------------------------------------------------

def load_image_labels():
    """Load image classification labels and return a dict keyed by image_id.

    Returns:
        dict mapping image_id (e.g. '25620157537652755_4') to image_type
        ('noodles', 'storefront', or 'other').
    """
    try:
        with open(IMAGE_LABELS_FILE, 'r', encoding='utf-8') as f:
            labels = json.load(f)
        return {entry['image_id']: entry['image_type'] for entry in labels if 'image_id' in entry and 'image_type' in entry}
    except FileNotFoundError:
        print(f"Warning: {IMAGE_LABELS_FILE} not found — images will have no type tags.")
        return {}
    except Exception as e:
        print(f"Warning: Could not load image labels: {e}")
        return {}



# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
INPUT_FILE = "output/group_posts.json"
OUTPUT_MAP = "docs/index.html"
OUTPUT_CSS = "docs/map.css"
OUTPUT_DATA = "docs/data.json"
GEOCODE_CACHE = "output/geocode_cache.json"
TEMPLATE_FILE = os.path.join(os.path.dirname(__file__), "map_template.html")
CSS_FILE = os.path.join(os.path.dirname(__file__), "map.css")

GROUP_URL = "https://www.facebook.com/groups/227074250721100/"

# Maximum number of images to include per post in the output (saves bandwidth)
MAX_IMAGES_PER_POST = 10

IMAGE_LABELS_FILE = "output/image_labels.json"

# Logged-in user name that may have leaked into scraped text.
# The scraper's "comment as <user>" UI element sometimes gets captured.
_SCRAPER_USER = "Jeremy"

ONEMAP_AUTH_URL = "https://www.onemap.gov.sg/api/auth/post/getToken"
ONEMAP_SEARCH_URL = "https://www.onemap.gov.sg/api/common/elastic/search"
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"

# Singapore bounding box — reject results outside this
SG_LAT_MIN, SG_LAT_MAX = 1.15, 1.47
SG_LNG_MIN, SG_LNG_MAX = 103.60, 104.05

# Centre of Singapore for default map view
SG_CENTRE = [1.3521, 103.8198]


# Load image classification labels (image_id → image_type)
_image_labels = load_image_labels()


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


def geocode_post(post, token, cache):
    """Try to geocode a post. Returns (lat, lng, matched_query, address) or None.

    Strategy:
      1. For each candidate, generate cleaned variations
      2. Try OneMap first (best for addresses, postal codes, building names)
      3. Fall back to Nominatim (best for POIs, stall names, businesses)
    """
    candidates = extract_location_candidates(post)
    if not candidates:
        return None

    # Collect all query variations across candidates
    all_queries = []  # (original_candidate, query_variation)
    for candidate in candidates:
        for variation in clean_query(candidate):
            all_queries.append((candidate, variation))

    # Phase 1: Try OneMap with all variations
    for original, query in all_queries:
        cache_key = f"onemap:{query.strip().lower()}"

        if cache_key in cache:
            cached = cache[cache_key]
            if cached is None:
                continue
            return (cached["lat"], cached["lng"], original, cached["address"])

        result = onemap_search(query, token)
        time.sleep(0.3)

        if result:
            lat, lng, address = result
            if is_food_venue(address, query):
                cache[cache_key] = {"lat": lat, "lng": lng, "address": address}
                return (lat, lng, original, address)
            else:
                cache[cache_key] = None
        else:
            cache[cache_key] = None

    # Phase 2: Try Nominatim with all variations
    for original, query in all_queries:
        cache_key = f"nominatim:{query.strip().lower()}"

        if cache_key in cache:
            cached = cache[cache_key]
            if cached is None:
                continue
            return (cached["lat"], cached["lng"], original, cached["address"])

        result = nominatim_search(query)
        time.sleep(1.1)  # Nominatim requires 1 req/sec

        if result:
            lat, lng, address = result
            if is_food_venue(address, query):
                cache[cache_key] = {"lat": lat, "lng": lng, "address": address}
                return (lat, lng, original, address)
            else:
                cache[cache_key] = None
        else:
            cache[cache_key] = None

    return None


# ---------------------------------------------------------------------------
# Text cleaning
# ---------------------------------------------------------------------------

def _clean_post_text(text):
    """Remove artifacts left by the scraper.

    The logged-in user's name (e.g. "Jeremy") sometimes appears as a
    standalone line sandwiched between the collapsed and expanded versions
    of the post text.  This strips it, as well as trailing numeric
    reaction counts that leaked in.
    """
    if not text:
        return text
    name = _SCRAPER_USER
    # Remove standalone line matching the user's name (case-insensitive)
    # Pattern: "\nJeremy\n" or trailing "\nJeremy"
    text = re.sub(
        rf'\n{re.escape(name)}\s*$', '', text, flags=re.I
    )
    text = re.sub(
        rf'\n{re.escape(name)}\n', '\n', text, flags=re.I
    )
    # Remove trailing bare numbers (leaked reaction counts like "\n32")
    text = re.sub(r'\n\d{1,4}\s*$', '', text)
    # Remove trailing "View more answers" UI leak
    text = re.sub(r'\nView more answers\s*$', '', text, flags=re.I)
    return text.strip()


# ---------------------------------------------------------------------------
# Sentiment analysis
# ---------------------------------------------------------------------------

# Positive keywords / phrases — food-context and Singlish aware
_POSITIVE = [
    # Strong positive
    r'\bbest\b', r'\bamazing\b', r'\bexcellent\b', r'\bfantastic\b',
    r'\boutstanding\b', r'\bperfect\b', r'\bincredible\b', r'\blegit\b',
    r'\bmust.?try\b', r'\bworth\b', r'\btop.?notch\b', r'\b10/10\b',
    # Moderate positive
    r'\bgood\b', r'\bgreat\b', r'\bnice\b', r'\bdelicious\b', r'\btasty\b',
    r'\byummy\b', r'\brecommend\b', r'\bfavou?rite\b', r'\bawesome\b',
    r'\blove(?:d|s)?\b', r'\bwonderful\b', r'\bsuperb\b',
    # Singlish / local positive
    r'\bshiok\b', r'\bsedap\b', r'\bpower\b', r'\bnot bad\b',
    r'\bquite good\b', r'\bdamn good\b', r'\bsolid\b',
    # Hokkien mee specific positive signals
    r'\bwok.?hei\b', r'\bfragran[ct]\b', r'\blard\b', r'\bcharcoal\b',
    r'\bqueue\b', r'\blong queue\b', r'\bsell.?out\b', r'\bsold.?out\b',
    r'\bbig.?prawn\b', r'\bfresh prawn\b', r'\bgood stuff\b',
    # Reaction signals
    r'\b(?:5|4\.5|4)\s*/\s*5\b',
    '\U0001F44D', '\u2764', '\U0001F60B', '\U0001F929',
]

# Negative keywords / phrases
_NEGATIVE = [
    # Strong negative
    r'\bterrible\b', r'\bhorrible\b', r'\bworst\b', r'\bawful\b',
    r'\bnever going back\b', r"\bdon'?t bother\b", r'\bavoid\b',
    r'\bdisgusting\b', r'\binedible\b',
    # Moderate negative
    r'\bbad\b', r'\bdisappoint\w*\b', r'\boverrated\b', r'\bmeh\b',
    r'\bmediocre\b', r'\bskip\b', r'\bnot.{0,5}good\b', r'\bnot.{0,5}nice\b',
    r'\bnot.{0,5}worth\b', r'\btoo wet\b', r'\btoo dry\b', r'\btoo salty\b',
    r'\bno taste\b', r'\btasteless\b', r'\bbland\b',
    # Singlish / local negative
    r'\bcmi\b', r'\bcannot make it\b', r'\bsoso\b', r'\bso.?so\b',
    r'\blor(?:\b|$)', r'\bok(?:ay)? only\b', r'\bnothing special\b',
    # Hokkien mee specific negative
    r'\bno pork\b', r'\bno lard\b', r'\bdecline\b', r'\bwen?t down\w*\b',
    r'\bnot.{0,10}same\b', r'\bused to be\b',
    # Reaction signals
    '\U0001F44E', '\U0001F922',
    r'\b[01]\s*/\s*5\b',
]

_POS_PATTERNS = [re.compile(p, re.I) for p in _POSITIVE]
_NEG_PATTERNS = [re.compile(p, re.I) for p in _NEGATIVE]


def _score_text(text):
    """Score a single text. Returns (positive_hits, negative_hits)."""
    if not text:
        return (0, 0)
    pos = sum(1 for p in _POS_PATTERNS if p.search(text))
    neg = sum(1 for p in _NEG_PATTERNS if p.search(text))
    return (pos, neg)


def compute_location_sentiment(posts_at_location):
    """Compute a sentiment score for a location from all its posts and comments.

    Returns a dict with:
      - score: float 0.0-5.0 (star rating), or None if insufficient data
      - positive: int total positive signals
      - negative: int total negative signals
      - total_signals: int total signals found
      - rated_comments: int number of comments that had sentiment signals
    """
    total_pos = 0
    total_neg = 0
    rated_comments = 0

    for post in posts_at_location:
        # Score the post text itself (often neutral/descriptive, lower weight)
        post_pos, post_neg = _score_text(post.get("text", ""))
        total_pos += post_pos
        total_neg += post_neg
        if post_pos or post_neg:
            rated_comments += 1

        # Score each comment (these are the real opinions)
        for comment in post.get("comments", []):
            c_pos, c_neg = _score_text(comment.get("text", ""))
            total_pos += c_pos
            total_neg += c_neg
            if c_pos or c_neg:
                rated_comments += 1

    total_signals = total_pos + total_neg

    # Need at least 2 signal-bearing texts to produce a rating
    if rated_comments < 2 or total_signals < 2:
        return {
            "score": None,
            "positive": total_pos,
            "negative": total_neg,
            "total_signals": total_signals,
            "rated_comments": rated_comments,
        }

    # Positive ratio → map to 1.0–5.0 star scale
    # 100% positive = 5.0, 50/50 = 3.0, 100% negative = 1.0
    ratio = total_pos / total_signals
    score = 1.0 + ratio * 4.0
    # Round to nearest 0.5
    score = round(score * 2) / 2

    return {
        "score": score,
        "positive": total_pos,
        "negative": total_neg,
        "total_signals": total_signals,
        "rated_comments": rated_comments,
    }


# ---------------------------------------------------------------------------
# Map generation
# ---------------------------------------------------------------------------
def build_site(geocoded_posts, total_posts):
    """Generate an interactive HTML map from the template and geocoded data."""
    # Group posts by location
    location_groups = {}
    for item in geocoded_posts:
        key = f"{item['lat']:.6f},{item['lng']:.6f}"
        if key not in location_groups:
            location_groups[key] = {
                "lat": item["lat"],
                "lng": item["lng"],
                "address": item["address"],
                "posts": [],
                "_raw_posts": [],  # keep originals for sentiment analysis
            }
        post = item["post"]
        location_groups[key]["_raw_posts"].append(post)

        # Extract a clean reaction count
        reactions_raw = post.get("reactions", "")
        reactions = ""
        if reactions_raw:
            m = re.match(r'(\d+)', reactions_raw)
            if m:
                reactions = m.group(1)

        post_id = post.get("post_id", "unknown")
        images = []
        for j, url in enumerate(post.get("images", [])[:MAX_IMAGES_PER_POST]):
            if not url:
                continue
            image_id = f"{post_id}_{j}"
            images.append({
                "url": url,
                "local": f"images/{image_id}.jpg",
                "type": _image_labels.get(image_id, "other"),
                "author": post.get("author", "Unknown"),
                "post_link": post.get("post_link", ""),
                "post_id": post_id,
            })

        location_groups[key]["posts"].append({
            "author": post.get("author", "Unknown"),
            "text": _clean_post_text(post.get("text", "")),
            "images": images,
            "post_link": post.get("post_link", ""),
            "timestamp": post.get("timestamp", ""),
            "comment_count": len(post.get("comments", [])),
            "reactions": reactions,
        })

    # Compute sentiment for each location
    for loc in location_groups.values():
        sentiment = compute_location_sentiment(loc["_raw_posts"])
        loc["sentiment"] = {
            "score": sentiment["score"],
            "positive": sentiment["positive"],
            "negative": sentiment["negative"],
            "rated_comments": sentiment["rated_comments"],
        }
        del loc["_raw_posts"]  # don't include raw posts in output

    # Assign a stable ID to each location (short hash of address)
    for loc in location_groups.values():
        loc["id"] = hashlib.sha256(
            loc["address"].lower().encode("utf-8")
        ).hexdigest()[:8]

    # Sort locations: most posts first, then alphabetically
    locations = sorted(
        location_groups.values(),
        key=lambda loc: (-len(loc["posts"]), loc["address"].lower()),
    )

    # Log sentiment stats
    rated = [l for l in locations if l["sentiment"]["score"] is not None]
    print(f"  Sentiment: {len(rated)}/{len(locations)} locations have ratings")
    if rated:
        avg = sum(l["sentiment"]["score"] for l in rated) / len(rated)
        print(f"  Average rating: {avg:.1f}/5.0")

    meta = {
        "total_posts": total_posts,
        "geocoded_count": len(geocoded_posts),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }

    # Full data written to data.json (fetched lazily for popup content)
    full_data = {
        "meta": meta,
        "locations": locations,
    }

    # Slim bootstrap inlined into the HTML — enough to build markers and sidebar cards
    def _slim_loc(loc):
        posts = loc.get("posts", [])
        # Include only the first image per location (for card thumbnail)
        first_img = None
        for p in posts:
            imgs = p.get("images", [])
            if imgs:
                first_img = imgs[0]
                break
        reactions = sum(int(p.get("reactions") or 0) for p in posts if str(p.get("reactions", "")).isdigit())
        return {
            "id": loc["id"],
            "lat": loc["lat"],
            "lng": loc["lng"],
            "address": loc["address"],
            "sentiment": loc.get("sentiment"),
            "post_count": len(posts),
            "reactions": reactions,
            "thumb": first_img,
        }

    bootstrap_data = {
        "meta": meta,
        "locations": [_slim_loc(loc) for loc in locations],
    }

    # Read template
    with open(TEMPLATE_FILE, "r", encoding="utf-8") as f:
        html = f.read()

    # Inject slim bootstrap
    html = html.replace("__MAP_DATA__", json.dumps(bootstrap_data, ensure_ascii=False))
    html = html.replace("__GROUP_URL__", GROUP_URL)

    return html, full_data


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    # Load posts
    if not os.path.exists(INPUT_FILE):
        print(f"Error: {INPUT_FILE} not found. Run extract_group.py first.")
        sys.exit(1)

    with open(INPUT_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    posts = data.get("posts", data) if isinstance(data, dict) else data
    print(f"Loaded {len(posts)} posts from {INPUT_FILE}")

    # Authenticate with OneMap
    print("Authenticating with OneMap...")
    token = get_onemap_token()
    print("  ✓ Token obtained\n")

    # Load geocode cache and invalidate stale entries
    cache = load_cache()
    print(f"Geocode cache: {len(cache)} entries")
    clean_stale_cache(cache)
    print()

    # Geocode each post
    geocoded = []
    skipped = 0
    for i, post in enumerate(posts):
        post_id = post.get("post_id", "?")
        candidates = extract_location_candidates(post)

        if not candidates:
            skipped += 1
            continue

        result = geocode_post(post, token, cache)
        if result:
            lat, lng, query, address = result
            geocoded.append({
                "post": post,
                "lat": lat,
                "lng": lng,
                "query": query,
                "address": address,
            })
            print(f"  ✓ [{i+1}/{len(posts)}] {post_id}: {query} → {address}")
        else:
            print(f"  ✗ [{i+1}/{len(posts)}] {post_id}: no match for {candidates[:2]}")

    # Save cache
    save_cache(cache)

    print(f"\nGeocoded: {len(geocoded)}/{len(posts)} posts ({skipped} had no location info)")

    if not geocoded:
        print("No posts could be geocoded. Nothing to map.")
        sys.exit(0)

    # Build and save site
    print("\nBuilding map...")
    html, full_data = build_site(geocoded, len(posts))

    os.makedirs(os.path.dirname(OUTPUT_MAP), exist_ok=True)
    with open(OUTPUT_MAP, "w", encoding="utf-8") as f:
        f.write(html)
    with open(OUTPUT_DATA, "w", encoding="utf-8") as f:
        json.dump(full_data, f, ensure_ascii=False)
    shutil.copy2(CSS_FILE, OUTPUT_CSS)

    print(f"Map saved to {OUTPUT_MAP}")
    print(f"Open in browser: file://{os.path.abspath(OUTPUT_MAP)}")


if __name__ == "__main__":
    main()
