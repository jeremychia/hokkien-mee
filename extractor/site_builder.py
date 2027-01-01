"""Build the map site: group geocoded posts into locations and render them.

Combines geocoded posts, image labels and sentiment into the slim bootstrap
JSON inlined in the HTML plus the full data.json, using map_template.html.
"""

import html as html_lib
import json
import os
import re
import string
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
SITE_URL = "https://jeremychia.github.io/hokkien-mee/"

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
# Stall list for readers without JavaScript (search engines and AI tools)
# ---------------------------------------------------------------------------
PRICE_SOURCE_NAMES = {"press": "a press article", "storefront": "a price board photo",
                      "post": "a group post", "comment": "a group comment"}


def _day(iso):
    """'4 Dec 2026' from an ISO date or timestamp."""
    when = datetime.fromisoformat(iso[:10])
    return f"{when.day} {when:%b %Y}"


def _month(iso):
    """'Oct 2026' from an ISO date, or '' when there is none."""
    return datetime.fromisoformat(iso[:10]).strftime("%b %Y") if iso else ""


def _money(amount):
    return f"${amount:g}" if amount == int(amount) else f"${amount:.2f}"


def _readable_address(address, postal):
    """'80 Circuit Road Market And Food Centre, Singapore 370080' from OneMap's upper-case address."""
    words = re.sub(r"\s+SINGAPORE(\s+\d{6})?\s*$", "", address.strip()).split()
    readable = []
    for word in words:  # OneMap repeats the road in the building name ("CIRCUIT ROAD CIRCUIT ROAD MARKET")
        readable.append(word)
        half = len(readable) // 2
        for size in range(half, 1, -1):
            if readable[-size:] == readable[-2 * size:-size]:
                del readable[-size:]
                break
    text = string.capwords(" ".join(readable)) if address.isupper() else " ".join(readable)
    return f"{text}, Singapore {postal}" if postal and postal not in text else text


def _price_amount(price):
    """'$6–$9', or 'from $6' for a long menu where only the entry price means anything."""
    if price["to"] is None:
        return f"from {_money(price['from'])}"
    if price["to"] > price["from"]:
        return f"{_money(price['from'])}–{_money(price['to'])}"
    return _money(price["from"])


def _price_text(price):
    """'$6–$9 (Oct 2026, from a price board photo)'."""
    amount = _price_amount(price)
    month = _month(price.get("date"))
    approx = "" if price.get("date_precision") == "day" else "c. "
    source = PRICE_SOURCE_NAMES.get(price.get("source"), "another source")
    return f"{amount} ({approx}{month}, from {source})" if month else f"{amount} (date unknown, from {source})"


def stall_list_html(locations, meta, group_url):
    """The stalls as plain HTML, so readers that don't run the map's script still see them.

    Leaves out members' names and post text: only what the map shows about the stall itself.
    """
    esc = html_lib.escape
    priced = [loc for loc in locations if loc.get("price")]
    summary = (
        f"This map lists {len(locations)} places in Singapore that sell Hokkien mee, "
        f"from {meta['geocoded_count']:,} posts in the "
        f'<a href="{esc(group_url)}">Hokkien Mee Hunting</a> Facebook group. '
        f"Each entry gives the stall, its address, the latest price found "
        f"({len(priced)} places have one) and a rating from members' comments. "
        f"Updated {_day(meta['generated_at'])}.")
    items = []
    for loc in locations:
        stalls = loc.get("stalls") or []
        address = _readable_address(loc["address"], loc.get("postal"))
        name = stalls[0]["name"] if stalls else address
        lines = [f'<h3><a href="?id={esc(loc["id"])}">{esc(name)}</a></h3>']
        if stalls:
            lines.append(f"<p>{esc(address)}</p>")
        if len(stalls) > 1:
            lines.append(f"<p>Also here: {esc(', '.join(s['name'] for s in stalls[1:]))}</p>")
        if loc.get("notice"):
            lines.append(f"<p><strong>{esc(loc['notice']['text'])}</strong></p>")
        facts = []
        if loc.get("price"):
            facts.append(f"Price: {esc(_price_text(loc['price']))}.")
        sentiment = loc.get("sentiment") or {}
        if sentiment.get("score") is not None:
            facts.append(f"Rating: {sentiment['score']:g} out of 5 from {sentiment['rated_comments']} member comments.")
        posts = loc["post_count"]
        facts.append(f"{posts} {'post' if posts == 1 else 'posts'} in the group.")
        lines.append(f"<p>{' '.join(facts)}</p>")
        for article in loc.get("press") or []:
            when = _month(article.get("date"))
            label = "Press" if article.get("focus") else "Also mentioned in"  # focus: the stall is in the title
            lines.append(f'<p>{label}: <a href="{esc(article["url"])}">{esc(article["title"] or article["url"])}</a>'
                         f" ({esc(article.get('source_name') or 'press')}{', ' + when if when else ''})</p>")
        items.append(f'<li id="stall-{esc(loc["id"])}">{"".join(lines)}</li>')
    return (f'<div class="static-stalls"><p class="static-summary">{summary}</p>'
            f'<ol>{"".join(items)}</ol></div>')


# Whether a place with a user-reported notice still sells Hokkien mee there
STILL_OPEN_BY_NOTICE = {"closed": False, "moved": False, "moving": True}


def _still_open(loc):
    status = (loc.get("notice") or {}).get("status")
    if status is None:
        return True
    if status not in STILL_OPEN_BY_NOTICE:
        print(f"  ! structured data: unknown notice status {status!r} at {loc['address']!r}, listed as open")
        return True
    return STILL_OPEN_BY_NOTICE[status]


def structured_data_json(locations):
    """schema.org list of the open places, for search engines; safe to put inside a <script> tag."""
    items = []
    for position, loc in enumerate((loc for loc in locations if _still_open(loc)), start=1):
        stalls = loc.get("stalls") or []
        street = _readable_address(loc["address"], None)
        place = {
            "@type": "Restaurant",
            "name": stalls[0]["name"] if stalls else street,
            "url": f"{SITE_URL}?id={loc['id']}",
            "servesCuisine": "Hokkien mee",
            "address": {"@type": "PostalAddress", "streetAddress": street, "addressCountry": "SG",
                        **({"postalCode": loc["postal"]} if loc.get("postal") else {})},
            "geo": {"@type": "GeoCoordinates", "latitude": round(loc["lat"], 6), "longitude": round(loc["lng"], 6)},
        }
        if loc.get("price"):
            place["priceRange"] = _price_amount(loc["price"])
        items.append({"@type": "ListItem", "position": position, "item": place})
    data = {"@context": "https://schema.org", "@type": "ItemList",
            "name": "Hokkien mee stalls in Singapore", "url": SITE_URL, "itemListElement": items}
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def sitemap_xml(meta):
    """The one-page sitemap, dated by the last rebuild."""
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f'  <url><loc>{SITE_URL}</loc><lastmod>{meta["generated_at"][:10]}</lastmod></url>\n'
            '</urlset>\n')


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
    shown = [{**loc, "price": price_summary(loc.get("prices")), "post_count": len(loc.get("posts", []))}
             for loc in locations]
    html = html.replace("__STALL_LIST__", stall_list_html(shown, meta, GROUP_URL))
    html = html.replace("__STRUCTURED_DATA__", structured_data_json(shown))
    html = html.replace("__UPDATED_ISO__", meta["generated_at"][:10])
    html = html.replace("__UPDATED__", _day(meta["generated_at"]))
    html = html.replace("__GROUP_URL__", GROUP_URL)

    return html, full_data
