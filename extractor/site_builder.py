"""Build the map site: group geocoded posts into locations and render them.

Combines geocoded posts, image labels and sentiment into the slim bootstrap
JSON inlined in the HTML plus the full data.json, using map_template.html.
"""

import json
import os
import re
from collections import defaultdict
from datetime import datetime, timezone

from geocoding import postal_in
from places import canonical_addresses, coord_key, load_notices, place_id
from press import place_canon, press_for_place
from prices import attach_press_prices, price_index, price_summary, prices_for_place
from sentiment import compute_location_sentiment
from stall_names import consolidate_stalls, foreign_sign_images, load_chains, place_aliases, stall_key

TEMPLATE_FILE = os.path.join(os.path.dirname(__file__), "map_template.html")

GROUP_URL = "https://www.facebook.com/groups/227074250721100/"

# Maximum number of images to include per post in the output (saves bandwidth)
MAX_IMAGES_PER_POST = 10

IMAGE_LABELS_FILE = "output/image_labels.json"

# Logged-in user name that may have leaked into scraped text.
# The scraper's "comment as <user>" UI element sometimes gets captured.
_SCRAPER_USER = "Jeremy"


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
def build_site(geocoded_posts, total_posts, stall_names=None, postals=None, press=None, prices=None):
    """Generate an interactive HTML map from the template and geocoded data.

    `geocoded_posts` items hold a typed `Post` under "post". `stall_names`
    maps post key -> name records (stall_names.load_stall_names); each place
    shows the stalls its posts name most. `postals` maps coord_key -> postal
    code for places whose address has none (geocoding.postal_for). `press` maps
    stall key -> food-site articles (press.load_press); each place lists the
    articles about the stalls it shows. `prices` is prices.load_prices(): dated
    price observations; a place that has any gets {"current", "history"}.
    """
    stall_names = stall_names or {}
    postals = postals or {}
    press = press or {}
    prices = prices or []
    # Group posts by location
    canonical = canonical_addresses(
        (i["lat"], i["lng"], i["address"]) for i in geocoded_posts
    )
    location_groups = {}
    for item in geocoded_posts:
        key = coord_key(item["lat"], item["lng"])
        if key not in location_groups:
            location_groups[key] = {
                "lat": item["lat"],
                "lng": item["lng"],
                "address": canonical[key],
                "posts": [],
                "_raw_posts": [],  # the Posts, kept for sentiment analysis
            }
        post = item["post"]
        location_groups[key]["_raw_posts"].append(post)

        # "" = none or unknown (the page shows nothing either way)
        reactions = str(post.reaction_count) if post.reaction_count else ""

        post_id = post.post_id
        images = []
        for j, url in enumerate(post.images[:MAX_IMAGES_PER_POST]):
            if not url:
                continue
            image_id = f"{post_id}_{j}"
            images.append({
                "url": url,
                "local": f"images/{image_id}.jpg",
                "type": _image_labels.get(image_id, "other"),
                "author": post.author,
                "post_link": post.post_link,
                "post_id": post_id,
            })

        location_groups[key]["posts"].append({
            "author": post.author,
            "text": _clean_post_text(post.text),
            "images": images,
            "post_link": post.post_link,
            "timestamp": post.age_label,
            "comment_count": len(post.comments),
            "reactions": reactions,
        })

    chains = load_chains()

    # Stalls that trade at more than one place price each outlet on its own.
    stalls_by_place = {
        key: consolidate_stalls((stall_names.get(p.key, ()) for p in loc["_raw_posts"]), loc["address"], chains)
        for key, loc in location_groups.items()}
    places_of = defaultdict(set)
    for key, stalls in stalls_by_place.items():
        for s in stalls:
            places_of[stall_key(s["name"])].add(key)
    # A photo of another stall's sign, caught in a post that compares two stalls, is not this place's.
    for key, loc in location_groups.items():
        here = {stall_key(s["name"]) for s in stalls_by_place[key]}
        elsewhere = {k for k, places in places_of.items() if places - {key}}
        if not here:
            continue
        for post, raw in zip(loc["posts"], loc["_raw_posts"]):
            gone = foreign_sign_images(stall_names.get(raw.key, ()), here, elsewhere)
            if gone:
                post["images"] = [im for im in post["images"] if im["local"][7:-4] not in gone]
    multi_outlet = {k for k, places in places_of.items() if len(places) > 1} \
        | {stall_key(c) for c in chains}

    # Compute sentiment for each location
    for loc in location_groups.values():
        sentiment = compute_location_sentiment(loc["_raw_posts"])
        loc["sentiment"] = {
            "score": sentiment["score"],
            "positive": sentiment["positive"],
            "negative": sentiment["negative"],
            "rated_comments": sentiment["rated_comments"],
        }
        loc["stalls"] = consolidate_stalls(
            (stall_names.get(p.key, ()) for p in loc["_raw_posts"]), loc["address"], chains)
        canon = place_canon(loc["address"], [stall_key(s["name"]) for s in loc["stalls"]] + list(press))
        loc["press"] = attach_press_prices(press_for_place(loc["stalls"], press, canon), prices, canon)
        found = prices_for_place(loc["stalls"], [p.key for p in loc["_raw_posts"]], prices, multi_outlet,
                                 place_aliases(loc["address"]))
        if found["history"]:  # left out when empty, so places without prices are unchanged
            loc["prices"] = found
        del loc["_raw_posts"]  # don't include raw posts in output

    # Assign a stable ID to each location (short hash of address)
    for key, loc in location_groups.items():
        loc["id"] = place_id(loc["address"])
        # Shown separately from the address so the ID above is unaffected.
        loc["postal"] = postal_in(loc["address"]) or postals.get(key)

    # Warnings from user reports (closed / moved / moving), shown on the card and popup
    for n in load_notices():
        hits = [l for l in location_groups.values() if n["address"].lower() in l["address"].lower()]
        if len(hits) != 1:
            print(f"  ! notices: {n['address']!r} matches {len(hits)} places, expected 1 (stale or mistyped?)")
            continue
        hits[0]["notice"] = {k: n[k] for k in ("status", "text") if k in n}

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
            "stalls": loc.get("stalls", []),
            "price": price_summary(loc.get("prices")),
            "press_count": len(loc.get("press") or []),  # for the card's press badge
            "postal": loc.get("postal"),
            "notice": loc.get("notice"),
            "post_count": len(posts),
            "reactions": reactions,
            "thumb": first_img,
        }

    bootstrap_data = {
        "meta": meta,
        "locations": [_slim_loc(loc) for loc in locations],
    }
    index = price_index([o for loc in locations for o in (loc.get("prices") or {}).get("current", [])], prices)
    if index:  # left out when there are no prices, so a site without them is unchanged
        bootstrap_data["price_index"] = index

    # Read template
    with open(TEMPLATE_FILE, "r", encoding="utf-8") as f:
        html = f.read()

    # Inject slim bootstrap
    html = html.replace("__MAP_DATA__", json.dumps(bootstrap_data, ensure_ascii=False))
    html = html.replace("__GROUP_URL__", GROUP_URL)

    return html, full_data
