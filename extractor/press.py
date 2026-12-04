"""Find press coverage of the stalls: food-site articles that mention them.

Pipeline position:  extract -> images -> classify -> names -> press -> map

Food sites (extractor/press_sources.json) are WordPress, so their public REST
search finds articles without scraping HTML. We search each site for the dish
("hokkien mee" ...) and for each well-attested stall by name, keep the article
text in a local cache, and match stall names against it offline. Matching is
conservative: a stall name made only of dish words ("Hokkien Mee") never
matches, and a one-word name must sit next to a dish word ("Chuan ... Hokkien
Mee") so that "Jackson" or "Umami" do not match unrelated articles.

Only the title, link, date and a one-sentence excerpt around the match are
published (output/derived/press.json); the full text stays in the git-ignored
cache. Each entry links to the article, so the site sends readers to it.

Usage:
    python extractor/press.py                 # fetch (cached) + match
    python extractor/press.py --no-fetch      # re-match from the cache only
    python extractor/press.py --no-per-stall  # dish searches only (fewer requests)
    python extractor/press.py --report        # list matches for review

Output:
    output/derived/press.json   {stall_key: [{source, title, url, date, snippet}]}
    output/press_cache.json     fetched articles + finished queries (git-ignored)
"""

import argparse
import html
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from collections import Counter, defaultdict
from typing import Dict, Iterable, List, Mapping, Optional

from mentions import read_mentions
from stall_names import (
    _GENERIC_WORDS,
    _LATIN_RE,
    _CJK_RE,
    _is_venue,
    _looks_like_address,
    _tokens,
    consolidate_stalls,
    fold_prefix_keys,
    load_chains,
    place_aliases,
    is_generic,
    load_stall_names,
    stall_key,
)

SOURCES_FILE = os.path.join(os.path.dirname(__file__), "press_sources.json")
CACHE_FILE = "output/press_cache.json"
PRESS_FILE = "output/derived/press.json"
MENTIONS_FILE = "output/derived/mentions.jsonl"

USER_AGENT = "hokkien-mee-map/0.1 (hobby project; links back to every article)"
PER_PAGE = 100
MAX_PAGES = 3          # per dish query; 300 results is far more than exist
DELAY = 1.0            # seconds between requests to one site (a source's "delay" overrides)
SNIPPET_CHARS = 240
MIN_STALL_POSTS = 2    # a stall needs this many group posts to get its own search
MAX_PER_STALL = 12     # articles shown per stall, newest first

DISH_NEAR = re.compile(r"hokkien|hokkian|prawn", re.I)  # not bare "mee"/"noodle": "Ah Huat Minced Meat Noodle" is another stall
# A one-word name ("Chuan", "Neighbourwok") counts when a dish word follows within STRICT_CHARS:
# "Chuan Fried Hokkien Mee", "The Neighbourwok has popular hokkien mee".
STRICT_NEAR = re.compile(r"hokkien|hokkian|\bmee\b|\bmie\b", re.I)
STRICT_CHARS = 25
# A few names are also everyday words ("shiok" = great), so near is not enough: "Swee Guan
# Hokkien Mee: Shiok charcoal-fried hokkien mee". For these only dish words may follow it,
# with at least one of hokkien/mee/prawn among them: "Shiok Hokkien Mee".
ADJECTIVE_CORES = {"shiok"}
STRICT_FOLLOW = re.compile(r"\s+((?:(?:fried|prawn|hokkien|hokkian|mee|mie|noodles?)\b[\s,&-]*)+)", re.I)
STRICT_KEY = re.compile(r"hokkien|hokkian|\bmee\b|\bmie\b|prawn", re.I)
NEAR_CHARS = 60        # a one-word name must be this close to a dish word

# Single words that are real names but far too common to attribute to a stall.
STOP_CORES = {"singapore", "house", "seafood", "tiong bahru", "changi village", "local delight", "kway teow", "golden mile", "golden", "mushroom", "jackson", "umami", "nook", "fire", "monkey", "eng", "you", "feng"}


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------
_TAG = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.S | re.I)
_SPACE = re.compile(r"\s+")


def to_text(markup: str) -> str:
    """Article HTML -> plain text."""
    return _SPACE.sub(" ", html.unescape(_TAG.sub(" ", markup or ""))).strip()


# Blocks that WordPress appends to a post and that are links to OTHER posts: an
# embedded "related post" card, a "People also read:" list, and the feed footer
# "The post X appeared first on SITE". Left in, they put another article's title
# into this one, and a stall in that title would be credited to the wrong article.
_EMBED = re.compile(r"<blockquote[^>]*wp-embedded-content.*?</blockquote>|<iframe[^>]*wp-embedded-content.*?</iframe>",
                    re.S | re.I)
_ALSO_READ = re.compile(
    r"<p[^>]*>\s*(?:<[^>]+>\s*)*(?:People also read|Also read|You may also like|You might also like)"
    r"\s*(?:<[^>]+>\s*)*:?\s*(?:<[^>]+>\s*)*</p>.*", re.S | re.I)  # label, tags/<br>, a colon that may sit outside them
_ALSO_READ_LINE = re.compile(r"<p[^>]*>\s*(?:<[^>]+>\s*)*(?:Also read|Read also)\s*:.*?</p>", re.S | re.I)  # one-paragraph link
_ALSO_READ_PAREN = re.compile(r"\(\s*(?:<[^>]+>\s*)*(?:Also read|Read also)\s*:.*?\)", re.S | re.I)  # "(Also read: <link>)" inside a paragraph
_FEED_FOOTER = re.compile(r"<p[^>]*>\s*The post\s.*?appeared first on.*?</p>", re.S | re.I)


def clean_html(markup: str) -> str:
    """Article HTML without its links to other posts (see above)."""
    markup = _ALSO_READ_PAREN.sub(" ", markup or "")
    return _ALSO_READ_LINE.sub(" ", _FEED_FOOTER.sub(" ", _ALSO_READ.sub(" ", _EMBED.sub(" ", markup))))


def _norm(text: str) -> str:
    """Casefold and flatten punctuation so "Ah-Huat's" and "ah huat" compare equal."""
    text = html.unescape(text).casefold().replace("’", "'")
    return _SPACE.sub(" ", re.sub(r"[^\w' 㐀-鿿]+", " ", text)).strip()


# ---------------------------------------------------------------------------
# Matching (pure; no network)
# ---------------------------------------------------------------------------
def name_patterns(name: str, aliases: Iterable[str] = ()) -> List[dict]:
    """How to look for one stall in text: [{"text", "needs_dish"}], or [] if the
    name is too weak to match on.

    The distinctive "core" is the name minus dish words ("Chuan Fried Hokkien
    Prawn Mee" -> "chuan"). A one-word core needs 5+ letters and a dish word within STRICT_CHARS after it (right after it, for ADJECTIVE_CORES). In an article,
    a Latin name only counts with a dish word (hokkien, prawn)
    within NEAR_CHARS, so "Ah Huat Minced Meat Noodle", "Seng Huat Bean Curd" or "15 Simon Road" are not
    stalls; a Chinese name of 2+ characters matches on its own.
    """
    out, seen = [], set()
    for n in [name, *aliases]:
        if not n or _looks_like_address(n) or is_generic(n):
            continue
        words = [w for w in _LATIN_RE.findall(_norm(n)) if w not in _GENERIC_WORDS]
        latin_ok = False
        if words:
            core = " ".join(words)
            single = len(words) == 1
            latin_ok = not (core in STOP_CORES or (single and len(core) < 5))
            if latin_ok and core not in seen:
                seen.add(core)
                pattern = {"text": core, "needs_dish": True, "strict": single}
                if single and core in ADJECTIVE_CORES:
                    pattern["adjacent"] = True
                out.append(pattern)
        # The Chinese part is the way in when there is no Latin part, or when the Latin part
        # is too common to use ("umami" in "乌妈咪 UMAMI"). Beside a usable Latin name it is left
        # alone: many Chinese halves are generic phrases (古早味 "old-school taste") that
        # would match unrelated articles. With a Latin part it needs 3+ characters.
        if not latin_ok:
            for cjk in _CJK_RE.findall(n):
                if len(cjk) >= (3 if words else 2) and cjk not in seen:
                    seen.add(cjk)
                    out.append({"text": cjk, "needs_dish": False})
    return out


_RELATED = re.compile(r"Other Related Entries.*?(?=\* Follow @|$)", re.S)


def strip_boilerplate(text: str) -> str:
    """Drop DanielFoodDiary's "Other Related Entries" lists: they name stalls
    that the article is not about."""
    return _RELATED.sub(" ", text)


def find_mention(text: str, patterns: Iterable[Mapping]):
    """Where a stall is named in plain article text: (excerpt, times) or None.

    The excerpt is the sentence of the first mention, SNIPPET_CHARS at most;
    `times` counts every mention, a rough measure of how much the article is
    about the stall.
    """
    flat = strip_boilerplate(text).replace("\u2019", "'")
    low = flat.casefold()
    first, times = None, 0
    for p in patterns:
        needle = p["text"]
        ascii_only = needle.isascii()
        regex = (re.compile(rf"(?<![\w']){re.escape(needle)}(?![\w])") if ascii_only
                 else re.compile(re.escape(needle)))
        for m in regex.finditer(low if ascii_only else flat):
            if p["needs_dish"]:
                if p.get("adjacent"):
                    run = STRICT_FOLLOW.match(flat, m.end())
                    if not (run and STRICT_KEY.search(run.group(1))):
                        continue
                elif p.get("strict"):
                    if not STRICT_NEAR.search(flat[m.end(): m.end() + STRICT_CHARS]):
                        continue
                elif not DISH_NEAR.search(flat[max(0, m.start() - NEAR_CHARS): m.end() + NEAR_CHARS]):
                    continue
            times += 1
            if first is None or m.start() < first[0]:
                first = (m.start(), m.end())
    if first is None:
        return None
    return _sentence(flat, *first), times


def _sentence(text: str, start: int, end: int) -> str:
    """The sentence around text[start:end], trimmed to SNIPPET_CHARS."""
    left = max(text.rfind(". ", 0, start), text.rfind("! ", 0, start), text.rfind("? ", 0, start))
    right_hits = [i for i in (text.find(". ", end), text.find("! ", end), text.find("? ", end)) if i != -1]
    right = min(right_hits) + 1 if right_hits else len(text)
    sentence = text[left + 2 if left != -1 else 0: right].strip()
    if len(sentence) <= SNIPPET_CHARS:
        return sentence
    rel = start - (left + 2 if left != -1 else 0)
    lo = max(0, rel - SNIPPET_CHARS // 2)
    clip = sentence[lo: lo + SNIPPET_CHARS].strip()
    return ("…" if lo else "") + clip + "…"


def match_articles(articles: Iterable[Mapping], stalls: Mapping[str, Mapping],
                   source_names: Mapping[str, str] = None) -> Dict[str, List[dict]]:
    """stall_key -> articles that mention it, most relevant first.

    `articles` have source, title, url, date, text. `stalls` maps stall_key ->
    {"name", "patterns"} (see name_patterns). `source_names` maps a source id
    to its display name. An article with the stall in its title ("focus") is
    about it and comes first (its excerpt is the first body sentence naming the
    stall, or the title when the body never does); then those naming it most; then the newest.
    """
    source_names = source_names or {}
    found = defaultdict(list)
    for a in articles:
        for key, stall in stalls.items():
            if not stall["patterns"]:
                continue
            in_title = find_mention(a["title"], stall["patterns"]) is not None
            hit = find_mention(a["text"], stall["patterns"])  # the excerpt comes from the body...
            if hit is None and in_title:
                hit = (a["title"], 0)  # ...unless only the title names the stall
            if hit:
                snippet, times = hit
                found[key].append({
                    "source": a["source"], "source_name": source_names.get(a["source"], a["source"]),
                    "title": a["title"], "url": a["url"], "date": a["date"][:10],
                    "focus": in_title, "mentions": times, "snippet": snippet,
                })
    rank = lambda e: (not e["focus"], -e["mentions"], _neg_date(e["date"]))
    return {k: sorted(v, key=rank)[:MAX_PER_STALL] for k, v in found.items()}


def _neg_date(date: str) -> str:
    """Sort key putting newer ISO dates first inside an ascending sort."""
    return "".join(chr(0x7e - ord(c)) if c.isdigit() else c for c in date)


def stalls_from_names(names_by_post: Mapping[str, List[dict]], aliases: Mapping[str, List[str]] = None,
                      only: Optional[Iterable[str]] = None):
    """stall_key -> {"name", "posts", "patterns"} for every named stall.

    `names_by_post` is stall_names.load_stall_names(). "posts" counts the group
    posts naming the stall, to pick which stalls deserve their own search.
    """
    aliases = {stall_key(k): v for k, v in (aliases or {}).items() if stall_key(k)}
    spellings = defaultdict(Counter)
    posts = Counter()
    for records in names_by_post.values():
        keys = set()
        for r in records:
            key = stall_key(r["name"])
            if key and not _looks_like_address(r["name"]) and not is_generic(r["name"]):
                spellings[key][r["name"].strip()] += 1
                keys.add(key)
        posts.update(keys)
    out = {}
    for key, sp in spellings.items():
        if only is not None and key not in only:
            continue
        names = [n for n, _ in sp.most_common()]
        pats = []
        for n in names:  # every spelling seen, so "AhJie" and "Ah Jie" both match
            pats += [p for p in name_patterns(n, aliases.get(key, ())) if p not in pats]
        out[key] = {"name": names[0], "posts": posts[key], "patterns": pats}
    return out


def displayed_stall_keys(names_by_post: Mapping[str, List[dict]], mentions) -> set:
    """Keys of the stalls the map shows, so press is matched to what a visitor
    sees (venue names like "Golden Mile" are dropped here, as on the map).

    `mentions` are the rows of mentions.jsonl; posts are grouped by place and
    consolidated exactly as site_builder does.
    """
    by_place = defaultdict(list)
    address = {}
    for m in mentions:
        if m.place_id:
            by_place[m.place_id].append(names_by_post.get(m.post_key, ()))
            address[m.place_id] = m.address
    chains = load_chains()
    keys = set()
    for pid, per_post in by_place.items():
        # A stall named after its own market ("Boon Keng" at Upper Boon Keng Market) is kept on the
        # map from its signboard, but its name alone would match every article about the area.
        shown = {stall_key(s["name"]) for s in consolidate_stalls(per_post, address[pid], chains)
                 if not (_tokens(s["name"]) and _is_venue(s["name"], address[pid]))}
        # A stall the map shows under one name may be written another way in the posts
        # ("Sing Hi Noodles" / "Sing Hi Fry"); articles can use either, so it is matched under all.
        raw = {stall_key(n["name"]) for post in per_post for n in post} - {None}
        canon = place_canon(address[pid], raw | shown)
        roots = {canon.get(k, k) for k in shown}
        keys |= shown | {k for k in raw if canon.get(k, k) in roots}
    return keys


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------
def load_sources(path: str = SOURCES_FILE) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_cache(path: str = CACHE_FILE) -> dict:
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {"articles": {}, "queries": {}}


def save_cache(cache: dict, path: str = CACHE_FILE) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"  # written whole, then swapped in: an interrupt can't leave half a cache
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    os.replace(tmp, path)


def parse_wp_post(source: Mapping, raw: Mapping) -> Optional[dict]:
    """One WordPress REST post -> a cache record (None if it has no link)."""
    url = raw.get("link")
    if not url:
        return None
    return {
        "source": source["id"],
        "title": to_text((raw.get("title") or {}).get("rendered", "")),
        "url": url,
        "date": raw.get("date") or "",
        "text": to_text(clean_html((raw.get("content") or {}).get("rendered", ""))),
    }


_XML_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")  # old posts carry stray control characters
CONTENT_NS = "{http://purl.org/rss/1.0/modules/content/}"
FEED_MAX_PAGES = 400   # a source's "max_pages" overrides
FEED_RESUME_BACK = 3   # an interrupted walk restarts this many pages before where it stopped


def parse_feed(source: Mapping, xml_text: str) -> List[dict]:
    """One page of an RSS feed -> cache records. Raises ET.ParseError on bad XML.

    The text is the item's full content (content:encoded) when the feed has it,
    otherwise its description (usually only an excerpt).
    """
    out = []
    for item in ET.fromstring(_XML_ILLEGAL.sub("", xml_text)).iter("item"):
        link = (item.findtext("link") or "").strip()
        if not link:
            continue
        try:
            date = parsedate_to_datetime(item.findtext("pubDate") or "").isoformat()
        except (TypeError, ValueError):
            date = ""
        out.append({
            "source": source["id"],
            "title": to_text(item.findtext("title") or ""),
            "url": link,
            "date": date,
            "text": to_text(clean_html(item.findtext(CONTENT_NS + "encoded") or item.findtext("description") or "")),
        })
    return out


def crawl_feed(session, source: Mapping, cache: dict, log=print, save=None, sleep=time.sleep) -> bool:
    """Walk a paged feed (?paged=1, 2, ...) into the cache. False if the site refused.

    For sites whose search is closed to us (Cloudflare) but whose feed is open.
    A feed has no search, so only articles that mention a dish word are kept;
    the rest would just fill the cache. A finished walk is marked, and later
    runs stop at the first page older than the newest article the last walk saw
    (new posts are at the front).
    An interrupted walk resumes a few pages before where it stopped.
    """
    sid = source["id"]
    done_key, page_key, newest_key = f"{sid}|feed-complete", f"{sid}|feed-page", f"{sid}|feed-newest"
    complete = done_key in cache["queries"]
    previous_newest = cache["queries"].get(newest_key, "")  # newest article seen by the last finished walk
    newest = ""
    start = 1 if complete else max(1, cache["queries"].get(page_key, 1) - FEED_RESUME_BACK)
    last = source.get("max_pages", FEED_MAX_PAGES)
    kept = 0
    for page in range(start, last + 1):
        r = session.get(source["feed"], timeout=60, params={"paged": page})
        if r.status_code == 404:  # WordPress: past the last page
            break
        if r.status_code != 200:
            log(f"  ✗ {source['name']}: HTTP {r.status_code} on feed page {page}")
            return False
        try:
            articles = parse_feed(source, r.text)
        except ET.ParseError:  # one bad page must not hide the years behind it
            log(f"  ! {source['name']}: feed page {page} is not valid XML, skipped")
            sleep(source.get("delay", DELAY))
            continue
        if not articles:
            break
        dates = [a["date"] for a in articles if a["date"]]
        newest = max([newest, *dates])
        # Everything on this page is older than the last walk's newest: already seen
        # (articles without a dish word are never cached, so the cache can't say).
        seen_before = complete and len(dates) == len(articles) and max(dates) <= previous_newest
        for a in articles:
            if a["url"] not in cache["articles"] and DISH_NEAR.search(a["title"] + " " + a["text"]):
                cache["articles"][a["url"]] = a
                kept += 1
        cache["queries"][page_key] = page
        if save and page % 25 == 0:
            save()
        if seen_before:
            break
        sleep(source.get("delay", DELAY))
    else:
        log(f"  {source['name']}: stopped at max_pages={last}; raise it in press_sources.json to go further back")
    cache["queries"][newest_key] = max(newest, previous_newest)
    cache["queries"][done_key] = cache["queries"].get(page_key, 0)
    log(f"  {source['name']}: {kept} new articles")
    return True


class SearchFailed(Exception):
    """A search kept failing at the network level (not refused by the site)."""


RETRIES = 3  # attempts per request on a network error (timeouts happen on a long crawl)


def _get(session, url, params, source, log, sleep):
    """session.get with retries on network errors; None if every attempt failed.

    A long crawl meets dropped connections. The usual cause is the machine
    sleeping mid-run: the first request after waking fails on a dead socket and
    the retry works.
    """
    for attempt in range(1, RETRIES + 1):
        try:
            return session.get(url, timeout=(10, 60), params=params)
        except OSError as e:  # requests' exceptions all derive from it
            log(f"  ! {source['name']}: {type(e).__name__}, attempt {attempt}/{RETRIES}")
            sleep(5 * attempt)
    return None


def search(session, source: Mapping, query: str, log=print, sleep=time.sleep,
           max_pages: int = MAX_PAGES) -> Optional[List[dict]]:
    """Every article a site returns for `query`, or None if the site refuses us."""
    found = []
    for page in range(1, max_pages + 1):
        r = _get(session, f"{source['api']}/posts", {
            "search": query, "per_page": PER_PAGE, "page": page,
            "_fields": "link,title,date,content"}, source, log, sleep)
        if r is None:
            raise SearchFailed(query)
        if r.status_code == 400 and page > 1:  # WordPress: page past the last one
            break
        if r.status_code != 200:
            log(f"  ✗ {source['name']}: HTTP {r.status_code} for {query!r}")
            return None
        batch = [a for a in (parse_wp_post(source, raw) for raw in r.json()) if a]
        found += batch
        if len(batch) < PER_PAGE:
            break
        time.sleep(source.get("delay", DELAY))
    return found


def fetch(sources: List[dict], queries_for: Mapping[str, List[str]], cache: dict, session, log=print,
          save=None, sleep=time.sleep, deep: Optional[Iterable[str]] = None) -> None:
    """Run every (site, query) not already in the cache; add articles to it.

    A site that refuses (403/5xx) is dropped for this run, so a blocked site
    costs one request, not one per query. Only the `deep` queries (all of them
    if None) read every page of results; the rest read the first page, which is
    plenty for a specific stall name. A network error is retried, then that
    one query is skipped (and tried again next run) rather than aborting the crawl.
    """
    blocked = set()
    for source in sources:
        if "feed" in source:
            log(f"{source['name']}: reading its feed")
            if not crawl_feed(session, source, cache, log, save, sleep):
                blocked.add(source["id"])
            if save:
                save()
            continue
        todo = [q for q in queries_for[source["id"]] if f"{source['id']}|{q}" not in cache["queries"]]
        log(f"{source['name']}: {len(todo)} queries to run")
        for n, q in enumerate(todo, 1):
            if source["id"] in blocked:
                break
            started = time.time()
            try:
                articles = search(session, source, q, log, sleep,
                                  MAX_PAGES if deep is None or q in deep else 1)
            except SearchFailed:  # not recorded as done, so the next run tries it again
                log(f"  ✗ {source['name']}: gave up on {q!r} for now")
                continue
            if articles is None:
                blocked.add(source["id"])
                break
            for a in articles:
                cache["articles"][a["url"]] = a
            cache["queries"][f"{source['id']}|{q}"] = len(articles)
            log(f"  {source['name']} [{n}/{len(todo)}] {q!r}: {len(articles)} articles, {time.time() - started:.0f}s")
            if save:
                save()
            sleep(source.get("delay", DELAY))
    if blocked:
        log("Skipped (refused): " + ", ".join(sorted(blocked)))
    for source in (x for x in sources if "api" in x):  # a site that answers 200 with nothing is usually a wrong api URL
        mine = [n for k, n in cache["queries"].items() if k.startswith(source["id"] + "|")]
        if mine and not any(mine):
            log(f"  ! {source['name']}: {len(mine)} searches, 0 articles. Is its api URL right?")


def per_stall_queries(stalls: Mapping[str, Mapping], min_posts: int = MIN_STALL_POSTS) -> List[str]:
    """A search term for each stall with enough group posts and a usable name."""
    terms = {}
    for key, s in stalls.items():
        if s["posts"] >= min_posts and s["patterns"]:
            terms[key] = s["patterns"][0]["text"]
    return sorted(set(terms.values()))


# ---------------------------------------------------------------------------
# Loading for the map
# ---------------------------------------------------------------------------
def load_press(path: str = PRESS_FILE) -> Dict[str, List[dict]]:
    """stall_key -> coverage. {} if the step hasn't run."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def place_canon(address: str, keys: Iterable[str]) -> Dict[str, str]:
    """Stall key -> the key it counts as at this place: spelling variants fold
    together (fold_prefix_keys) and the "same_stall" overrides for the address apply."""
    aliases = place_aliases(address)
    return {k: aliases.get(v, v) for k, v in fold_prefix_keys(keys).items()}


def press_for_place(stalls: Iterable[Mapping], press: Mapping[str, List[dict]],
                    canon: Optional[Mapping[str, str]] = None) -> List[dict]:
    """Coverage for the stalls shown at one place, one entry per article.

    Each entry names the stall it is about. Newest first. `canon` (place_canon)
    lets a stall shown under one spelling collect articles filed under another.
    """
    canon = canon or {}
    seen, out = set(), []
    for s in stalls:
        key = stall_key(s["name"]) or ""
        root = canon.get(key, key)
        for pkey, entries in press.items():
            if canon.get(pkey, pkey) != root:
                continue
            for e in entries:
                if e["url"] not in seen:
                    seen.add(e["url"])
                    out.append({**e, "stall": s["name"]})
    return sorted(out, key=lambda e: e["date"], reverse=True)


# ---------------------------------------------------------------------------
# Running it
# ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--no-fetch", action="store_true", help="match from the cache, no network")
    ap.add_argument("--no-per-stall", action="store_true", help="skip the per-stall searches")
    ap.add_argument("--min-posts", type=int, default=MIN_STALL_POSTS,
                    help="group posts a stall needs to be searched by name")
    ap.add_argument("--report", action="store_true", help="print every match for review")
    args = ap.parse_args(argv)

    config = load_sources()
    names = load_stall_names()
    if not names:
        sys.exit("No stall names yet: run ./run.sh names first.")
    shown = displayed_stall_keys(names, read_mentions(MENTIONS_FILE))
    stalls = stalls_from_names(names, config.get("aliases"), only=shown)
    print(f"{len(stalls)} stalls shown on the map")

    cache = load_cache()
    if not args.no_fetch:
        import requests
        session = requests.Session()
        session.headers["User-Agent"] = USER_AGENT
        extra = [] if args.no_per_stall else per_stall_queries(stalls, args.min_posts)
        queries = {s["id"]: config["queries"] + extra for s in config["sources"]}
        fetch(config["sources"], queries, cache, session, save=lambda: save_cache(cache),
              deep=set(config["queries"]))
    save_cache(cache)
    print(f"{len(cache['articles'])} articles cached")

    press = match_articles(cache["articles"].values(), stalls,
                           {src["id"]: src["name"] for src in config["sources"]})
    os.makedirs(os.path.dirname(PRESS_FILE), exist_ok=True)
    with open(PRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(press, f, ensure_ascii=False, indent=1, sort_keys=True)
    articles = {e["url"] for v in press.values() for e in v}
    print(f"{len(press)} stalls have coverage ({len(articles)} articles) → {PRESS_FILE}")

    if args.report:
        for key, entries in sorted(press.items(), key=lambda kv: -len(kv[1])):
            print(f"\n{stalls[key]['name']}  ({len(entries)})")
            for e in entries:
                print(f"  [{e['source']}] {e['date']} {e['title']}\n      {e['snippet']}")


if __name__ == "__main__":
    main()
