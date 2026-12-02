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

import json
import os
import shutil
import sys

from geocoding import (
    clean_stale_cache,
    geocode_post,
    get_onemap_token,
    load_cache,
    save_cache,
)
from locations import extract_location_candidates
from mentions import build_mention, with_canonical_places, write_mentions
from posts import parse_post
from site_builder import build_site

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
INPUT_FILE = "output/group_posts.json"
OUTPUT_MAP = "docs/index.html"
OUTPUT_CSS = "docs/map.css"
OUTPUT_DATA = "docs/data.json"
OUTPUT_MENTIONS = "output/derived/mentions.jsonl"
CSS_FILE = os.path.join(os.path.dirname(__file__), "map.css")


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

    raw_posts = data.get("posts", data) if isinstance(data, dict) else data
    print(f"Loaded {len(raw_posts)} posts from {INPUT_FILE}")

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
    mentions = []
    skipped = 0
    for i, raw in enumerate(raw_posts):
        post = parse_post(raw)  # the one place raw scraper dicts become typed
        post_id = post.post_id or "?"
        candidates = extract_location_candidates(post)

        if not candidates:
            skipped += 1
            mentions.append(build_mention(post.key, candidates, None))
            continue

        result = geocode_post(post, token, cache)
        mentions.append(build_mention(post.key, candidates, result))
        if result:
            lat, lng, query, address = result
            geocoded.append({
                "post": raw,  # site_builder still reads the raw dict (migrated next)
                "lat": lat,
                "lng": lng,
                "query": query,
                "address": address,
            })
            print(f"  ✓ [{i+1}/{len(raw_posts)}] {post_id}: {query} → {address}")
        else:
            print(f"  ✗ [{i+1}/{len(raw_posts)}] {post_id}: no match for {candidates[:2]}")

    # Save cache and the per-post decisions
    save_cache(cache)
    os.makedirs(os.path.dirname(OUTPUT_MENTIONS), exist_ok=True)
    write_mentions(OUTPUT_MENTIONS, with_canonical_places(mentions))

    print(f"\nGeocoded: {len(geocoded)}/{len(raw_posts)} posts ({skipped} had no location info)")

    if not geocoded:
        print("No posts could be geocoded. Nothing to map.")
        sys.exit(0)

    # Build and save site
    print("\nBuilding map...")
    html, full_data = build_site(geocoded, len(raw_posts))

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
