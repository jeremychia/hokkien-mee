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
    geocode_candidates,
    geocode_tiers,
    get_onemap_token,
    load_cache,
    load_postal_cache,
    postal_for,
    postal_in,
    save_cache,
    save_postal_cache,
)
from locations import extract_candidates, split_tiers
from places import apply_post_overrides, coord_key, load_post_overrides, load_same_place, same_place_moves
from dataclasses import replace

from mentions import RESOLVED, build_mention, with_canonical_places, write_mentions
from posts import load_posts
from press import load_press
from prices import load_prices
from site_builder import build_site, sitemap_xml
from stall_names import load_chains, load_stall_names, sign_names_by_post

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
INPUT_FILE = "output/group_posts.json"
OUTPUT_MAP = "docs/index.html"
OUTPUT_CSS = "docs/map.css"
OUTPUT_DATA = "docs/data.json"
OUTPUT_SITEMAP = "docs/sitemap.xml"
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

    posts = load_posts(INPUT_FILE)  # the one place raw scraper JSON becomes typed
    print(f"Loaded {len(posts)} posts from {INPUT_FILE}")

    # Authenticate with OneMap
    print("Authenticating with OneMap...")
    token = get_onemap_token()
    print("  ✓ Token obtained\n")

    stall_names = load_stall_names()  # {} until `./run.sh names` has run
    sign_names = sign_names_by_post(chains=load_chains())
    print(f"Stall names for {len(stall_names)} posts ({len(sign_names)} usable sign names)")

    # Load geocode cache and invalidate stale entries
    cache = load_cache()
    print(f"Geocode cache: {len(cache)} entries")
    clean_stale_cache(cache)
    print()

    # Geocode each post
    geocoded = []
    mentions = []
    skipped = 0
    for i, post in enumerate(posts):
        post_id = post.post_id or "?"
        found = extract_candidates(post, sign_names.get(post.key, ()))
        candidates = [c.text for c in found]
        sources = {c.text: c.source for c in found}

        if not candidates:
            skipped += 1
            mentions.append(build_mention(post.key, candidates, None))
            continue

        result = geocode_tiers(split_tiers(found), token, cache)
        mentions.append(build_mention(post.key, candidates, result, sources))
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

    # Single posts pinned to the wrong place, or not about a stall (see "post_places" and
    # "excluded_posts" in location_overrides.json)
    post_places, excluded = load_post_overrides()
    def geocode_query(query):
        hit = geocode_candidates([query], token, cache)
        return (hit[0], hit[1], hit[3]) if hit else None
    geocoded, mentions, problems = apply_post_overrides(
        geocoded, mentions, posts, post_places, excluded, geocode=geocode_query)
    for problem in problems:
        print(f"  ! {problem} (stale or mistyped override?)")
    if post_places or excluded:
        print(f"  Post overrides: {len(post_places)} pinned, {len(excluded)} excluded")

    # One real place pinned more than once (see "same_place" in location_overrides.json)
    moves, missing = same_place_moves(
        [(g["lat"], g["lng"], g["address"]) for g in geocoded], load_same_place())
    for address in missing:
        print(f"  ! same_place: no post resolved to {address!r} (stale or mistyped override?)")
    if moves:
        def moved(lat, lng):
            return moves.get(coord_key(lat, lng))
        geocoded = [{**g, **dict(zip(("lat", "lng", "address"), moved(g["lat"], g["lng"])))}
                    if moved(g["lat"], g["lng"]) else g for g in geocoded]
        mentions = [replace(m, **dict(zip(("lat", "lng", "address"), moved(m.lat, m.lng))))
                    if m.status == RESOLVED and moved(m.lat, m.lng) else m for m in mentions]
        print(f"  Merged {len(moves)} duplicate pins into their places")

    # Save cache and the per-post decisions
    save_cache(cache)
    os.makedirs(os.path.dirname(OUTPUT_MENTIONS), exist_ok=True)
    write_mentions(OUTPUT_MENTIONS, with_canonical_places(mentions))

    print(f"\nGeocoded: {len(geocoded)}/{len(posts)} posts ({skipped} had no location info)")

    if not geocoded:
        print("No posts could be geocoded. Nothing to map.")
        sys.exit(0)

    # Postal codes for places whose address has none (people navigate by them)
    postal_cache = load_postal_cache()
    postals = {}
    for g in geocoded:
        key = coord_key(g["lat"], g["lng"])
        if key not in postals and not postal_in(g["address"]):
            postals[key] = postal_for(g["lat"], g["lng"], token, postal_cache)
    save_postal_cache(postal_cache)
    print(f"Postal codes looked up for {len(postals)} places "
          f"({sum(1 for v in postals.values() if v)} found)")

    # Build and save site
    print("\nBuilding map...")
    html, full_data = build_site(geocoded, len(posts), stall_names, postals, load_press(), load_prices())

    os.makedirs(os.path.dirname(OUTPUT_MAP), exist_ok=True)
    with open(OUTPUT_MAP, "w", encoding="utf-8") as f:
        f.write(html)
    with open(OUTPUT_DATA, "w", encoding="utf-8") as f:
        json.dump(full_data, f, ensure_ascii=False)
    shutil.copy2(CSS_FILE, OUTPUT_CSS)
    with open(OUTPUT_SITEMAP, "w", encoding="utf-8") as f:
        f.write(sitemap_xml(full_data["meta"]))

    print(f"Map saved to {OUTPUT_MAP}")
    print(f"Open in browser: file://{os.path.abspath(OUTPUT_MAP)}")


if __name__ == "__main__":
    main()
