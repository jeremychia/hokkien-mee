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
from datetime import datetime, timezone

from geocoding import (
    clean_stale_cache,
    geocode_post,
    get_onemap_token,
    load_cache,
    save_cache,
)
from locations import extract_location_candidates
from sentiment import compute_location_sentiment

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
TEMPLATE_FILE = os.path.join(os.path.dirname(__file__), "map_template.html")
CSS_FILE = os.path.join(os.path.dirname(__file__), "map.css")

GROUP_URL = "https://www.facebook.com/groups/227074250721100/"

# Maximum number of images to include per post in the output (saves bandwidth)
MAX_IMAGES_PER_POST = 10

IMAGE_LABELS_FILE = "output/image_labels.json"

# Logged-in user name that may have leaked into scraped text.
# The scraper's "comment as <user>" UI element sometimes gets captured.
_SCRAPER_USER = "Jeremy"



# Centre of Singapore for default map view
SG_CENTRE = [1.3521, 103.8198]


# Load image classification labels (image_id → image_type)
_image_labels = load_image_labels()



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
