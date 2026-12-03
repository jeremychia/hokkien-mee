"""Find what each stall charges, and when: prices from press, posts and photos.

Pipeline position:  extract -> images -> classify -> names -> press -> prices -> map

A price is only useful with the date it was true, so every observation carries
one. Three kinds of source, most trusted first:

    press       a food-site article that names the stall (dated by publication)
    storefront  a photo of the stall's price board in a group post (dated by the post)
    post/comment  someone writing "it's $5 now" (dated by the post or comment)

A model reads each source and lists the price of each portion of the dish
("small $4", "large $6"). Add-ons (extra prawns, squid, lard), drinks and other
dishes are left out. Then the numbers are checked by code, not trusted:

  * for text sources, the quote the model gives must appear in the source and
    every amount it reports must appear inside that quote;
  * every amount must be a plausible plate price (MIN_PRICE..MAX_PRICE);
  * reads that the model itself marks low-confidence are kept in the cache but
    never published.

Photos cannot be checked that way, so each read keeps the board text the model
transcribed: `--report` prints it next to the amounts for a human to compare.

Dates are as good as the source's. Press dates are exact. Facebook only shows
"4w" or "2 days ago", so a post's date is the scrape time minus that age and
carries a `date_precision` ("week" means +/- a week). A date the source states
itself ("new prices from 1 Mar 2026") is kept as `as_of`.

Usage:
    python extractor/prices.py                   # read what's new, then build
    python extractor/prices.py --dry-run         # count what would be read
    python extractor/prices.py --limit 20        # read at most 20 new sources
    python extractor/prices.py --only press      # press | storefront | post
    python extractor/prices.py --no-read         # rebuild from the cache, no model calls
    python extractor/prices.py --report          # print every observation for review

Output:
    output/derived/prices.json        observations, read by the map
    output/derived/price_reads.json   cache of every model read (resumable)
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import defaultdict
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Dict, Iterable, List, Mapping, Optional

from posts import Post, load_posts
from stall_names import (
    _looks_like_address,
    find_claude_bin,
    fold_prefix_keys,
    place_aliases,
    is_generic,
    load_json,
    load_stall_names,
    save_json,
    stall_key,
    storefront_images,
)

POSTS_FILE = "output/group_posts.json"
LABELS_FILE = "output/image_labels.json"
READS_FILE = "output/derived/price_reads.json"
PRICES_FILE = "output/derived/prices.json"
PRESS_FILE = "output/derived/press.json"
PRESS_CACHE_FILE = "output/press_cache.json"

# Bump when a prompt changes meaningfully: every cached read is then redone.
PROMPT_VERSION = 1

# One plate of hokkien mee. Cheaper is a misread, dearer is a catering tray.
MIN_PRICE = 2.0
MAX_PRICE = 60.0

IMAGE_MODEL = "sonnet"  # the CLI takes an alias. Digits on a blurry board are the hard part.
TEXT_MODEL = "haiku"    # text reads are checked against the source, so a small model will do
API_IMAGE_MODEL = "claude-sonnet-5-5"
API_TEXT_MODEL = "claude-haiku-5-5"

LIMIT_HIT = re.compile(r"hit your .*limit|usage limit|rate limit|overloaded", re.I)

CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}
MIN_CONFIDENCE = "medium"

SOURCE_PRESS = "press"
SOURCE_STOREFRONT = "storefront"
SOURCE_POST = "post"
SOURCE_COMMENT = "comment"
# When two observations are about the same time, the more trusted one leads.
SOURCE_RANK = {SOURCE_PRESS: 3, SOURCE_STOREFRONT: 2, SOURCE_POST: 1, SOURCE_COMMENT: 0}
# A stall with several outlets can price each differently, and press is about the stall,
# not the outlet. Here a photo or post at this very outlet is the better evidence.
OUTLET_RANK = {SOURCE_STOREFRONT: 3, SOURCE_PRESS: 2, SOURCE_POST: 1, SOURCE_COMMENT: 0}
RANK_WINDOW_DAYS = 45
BOARD_WINDOW_DAYS = 365
MAX_SIZES = 5  # a plain board has up to this many prices; more is a menu of different dishes

# ---------------------------------------------------------------------------
# What a price looks like
# ---------------------------------------------------------------------------
# "$5", "S$5.50", "5 dollars", "5 bucks", "5块": the forms worth sending to a model.
PRICE_TOKEN = re.compile(
    r"(?:S?\$\s?\d|\b\d+(?:\.\d{1,2})?\s*(?:dollars?|bucks?|sgd)\b|\d+\s*[块塊])", re.I)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def has_price(text: str) -> bool:
    return bool(PRICE_TOKEN.search(text or ""))


def _norm(text: str) -> str:
    """Quotes survive line breaks, curly apostrophes and spacing differences."""
    text = (text or "").replace("’", "'").replace("‘", "'")
    text = text.replace("“", '"').replace("”", '"').replace(" ", " ")
    return re.sub(r"\s+", " ", text).strip().casefold()


_RAISED = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def amount_in(quote: str, amount: float) -> bool:
    """Whether `amount` is one of the numbers written in `quote` ("$4.50" has 4.5).

    Boards often print cents as small raised digits ($5⁵⁰ is $5.50), which text
    flattens to "$550". No plate costs $550, so a 3-4 digit number that is the
    amount in cents is accepted as that amount.
    """
    for n in _NUMBER.findall((quote or "").translate(_RAISED)):
        if abs(float(n) - amount) < 1e-9:
            return True
        if n.isdigit() and 3 <= len(n) <= 4 and abs(int(n) / 100 - amount) < 1e-9:
            return True
    return False


def plausible(amount) -> bool:
    return isinstance(amount, (int, float)) and MIN_PRICE <= amount <= MAX_PRICE


# ---------------------------------------------------------------------------
# What we ask the model
# ---------------------------------------------------------------------------
SCOPE = (
    "We want the price of each portion of the stall's Hokkien Mee (fried prawn "
    "noodles): for example Small $4, Medium $5, Large $6, or a plain list "
    "$4 / $5 / $6 when no sizes are named. Report one entry per portion, with the "
    "portion's name as written in 'label' (null if unnamed). Leave out extras and "
    "add-ons (extra prawns, squid, pork belly, lard, egg, sambal, more noodles), "
    "drinks, sides, and any other dish (kway teow, oyster omelette, carrot cake). "
    "Amounts are Singapore dollars as plain numbers: 5 or 5.5, not '$5'. "
    "If the source states the date the prices apply from, or a revision such as "
    "'new prices from 1 March 2026', put it in 'as_of' as written. Never guess "
    "or work out a price that is not written down. If no portion price is given, "
    "return an empty list."
)

PROMO = (
    "Report the regular price only: skip promotions, discounts, anniversary or "
    "opening deals, festive specials and any other limited-time price (for example "
    "'$2 promo on Labour Day'). Also skip stripped-down versions that are not the "
    "usual plate ('kosong' or no-ingredient noodles, noodles only, no toppings) and "
    "set meals or combos."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "prices": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": ["string", "null"],
                              "description": "Portion name as written (Small, 2 pax...), null if none."},
                    "amount": {"type": "number", "description": "Singapore dollars."},
                    "quote": {"type": "string",
                              "description": "The exact words (or board line) showing this price."},
                    "from": {"type": ["string", "null"],
                             "description": "For a post with comments: 'post' or 'comment N'."},
                },
                "required": ["label", "amount", "quote"],
            },
        },
        "as_of": {"type": ["string", "null"],
                  "description": "A date the source itself gives for these prices, as written."},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"],
                       "description": "high = clearly written; low = blurry, partial or unsure."},
        "board_text": {"type": "string",
                       "description": "For a photo: the price lines you could read, as written."},
    },
    "required": ["prices", "confidence"],
}

IMAGE_PROMPT = (
    "This photo was posted in a Singapore Hokkien Mee (fried prawn noodle) food "
    "group. Look for a price board, menu or sign at the stall that states what "
    "the Hokkien Mee costs. " + SCOPE + " Read only what is legible; if digits "
    "are blurred or cut off, leave that price out and lower your confidence. "
    "Cents are often printed as small raised digits beside the dollar figure: "
    "$5 with a small raised 50 is $5.50, not $550. Report 5.5 and write the "
    "quote with a decimal point ($5.50). "
    "Copy the legible price lines into 'board_text' exactly as written, and use "
    "the relevant line for each 'quote'."
)

POST_PROMPT = (
    "Below is a post from a Singapore Hokkien Mee food group, then its comments. "
    "Find what the stall the post is about charges for its Hokkien Mee. "
    + SCOPE + " Only use prices stated for that stall: ignore prices of other "
    "stalls, comparisons ('Ah Huat is $6'), and prices of other dishes. Copy each "
    "'quote' character for character from the text, and say in 'from' whether it "
    "is in the 'post' or in 'comment N'. If a commenter corrects the price "
    "(\"now $6\"), report the newer price. "
    + PROMO
)

PRESS_PROMPT = (
    "Below is part of a food-site article. Find what {stall} charges for its "
    "Hokkien Mee (fried prawn noodles). " + SCOPE + " Only use prices stated "
    "for {stall}: other stalls in the same article are not wanted. Copy each "
    "'quote' character for character from the article text. "
    + PROMO
)


def post_text(post: Post, max_chars: int = 6000) -> str:
    """The post and its comments, numbered so a read can say which one a price is in."""
    parts = ["[post]\n" + post.text.strip()]
    for i, c in enumerate(post.comments, 1):
        if c.text.strip():
            parts.append(f"[comment {i}]\n{c.text.strip()}")
    return "\n\n".join(parts)[:max_chars]


def press_excerpt(text: str, patterns: Iterable[Mapping], focus: bool,
                  whole: int = 9000, window: int = 700, cap: int = 6000) -> str:
    """The part of an article worth reading for one stall's prices.

    An article about the stall (its name is in the title) is read from the top:
    prices sit anywhere in it. In a roundup only the paragraphs around each
    mention are read, so the other stalls' prices are not mixed in.
    """
    text = (text or "").replace("’", "'")
    if focus:
        return text[:whole]
    low = text.casefold()
    spans = []
    for p in patterns:
        needle = p["text"].casefold()
        start = 0
        while (i := low.find(needle, start)) != -1:
            spans.append((max(0, i - window // 3), min(len(text), i + len(needle) + window)))
            start = i + len(needle)
    spans.sort()
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return " […] ".join(text[a:b] for a, b in merged)[:cap]


# ---------------------------------------------------------------------------
# Asking the model
# ---------------------------------------------------------------------------
class Reader:
    """`text(prompt)` and `image(path, prompt)` -> a dict shaped like SCHEMA.

    cli (default) runs `claude -p`, so it uses the Claude Code login and needs
    no API key; api calls the Anthropic API directly (ANTHROPIC_API_KEY).
    """

    def __init__(self, backend="cli", image_model=None, text_model=None):
        self.backend = backend
        if backend == "cli":
            self.bin = find_claude_bin()
            if not self.bin:
                sys.exit("Error: claude CLI not found. Set CLAUDE_BIN to its path.")
            self.workdir = tempfile.mkdtemp()  # empty: no project context loaded per call
            self.image_model = image_model or IMAGE_MODEL
            self.text_model = text_model or TEXT_MODEL
        else:
            from stall_names import make_client
            self.client = make_client()
            self.image_model = image_model or API_IMAGE_MODEL
            self.text_model = text_model or API_TEXT_MODEL

    def text(self, prompt: str) -> dict:
        if self.backend == "cli":
            return self._cli(prompt, self.text_model, image_path=None)
        return self._api(prompt, self.text_model, None)

    def image(self, path: str, prompt: str) -> dict:
        if self.backend == "cli":
            return self._cli(prompt, self.image_model, image_path=path)
        return self._api(prompt, self.image_model, path)

    def _cli(self, prompt, model, image_path, timeout=240):
        import subprocess
        cmd = [self.bin, "-p", "--model", model]
        if image_path:
            image_path = os.path.abspath(image_path)
            cmd += ["--tools", "Read", "--allowedTools", "Read",
                    "--add-dir", os.path.dirname(image_path)]
            prompt = f"Read the image file {image_path}.\n\n{prompt}"
        else:
            cmd += ["--tools", ""]
        # --add-dir takes any number of values, so it must not sit just before the prompt.
        cmd += ["--strict-mcp-config", "--disable-slash-commands",
                "--setting-sources", "user", "--no-session-persistence",
                "--output-format", "json", "--json-schema", json.dumps(SCHEMA)]
        proc = subprocess.run(cmd + [prompt], capture_output=True, text=True,
                              cwd=self.workdir, timeout=timeout, stdin=subprocess.DEVNULL)
        try:
            out = json.loads(proc.stdout)
        except ValueError:
            raise RuntimeError(f"claude CLI gave no JSON (exit {proc.returncode}): "
                               f"{(proc.stderr or proc.stdout)[:200]}")
        if out.get("is_error") or not out.get("structured_output"):
            raise RuntimeError(f"claude CLI error: {str(out.get('result'))[:200]}")
        return out["structured_output"]

    def _api(self, prompt, model, image_path):
        import base64
        import mimetypes
        content = []
        if image_path:
            with open(image_path, "rb") as f:
                data = base64.standard_b64encode(f.read()).decode("ascii")
            content.append({"type": "image", "source": {
                "type": "base64", "media_type": mimetypes.guess_type(image_path)[0] or "image/jpeg",
                "data": data}})
        content.append({"type": "text", "text": prompt})
        tool = {"name": "report_prices", "description": "Report the prices found.",
                "input_schema": SCHEMA}
        response = self.client.messages.create(
            model=model, max_tokens=1500, tools=[tool],
            tool_choice={"type": "tool", "name": tool["name"]},
            messages=[{"role": "user", "content": content}])
        for block in response.content:
            if getattr(block, "type", None) == "tool_use":
                return block.input
        raise RuntimeError("no tool result")


# ---------------------------------------------------------------------------
# Checking what the model said
# ---------------------------------------------------------------------------
def check_read(raw: Mapping, source_text: Optional[str] = None) -> dict:
    """Keep only the prices that survive the checks; say why the others did not.

    `source_text` is the text the model read (None for a photo, which cannot be
    checked this way). Returns {"prices", "confidence", "as_of", "board_text",
    "rejected"}; "prices" is [] when nothing survives.
    """
    confidence = raw.get("confidence")
    if confidence not in CONFIDENCE_RANK:
        confidence = "low"
    haystack = _norm(source_text) if source_text is not None else None
    kept, rejected, seen = [], [], set()
    for p in raw.get("prices") or []:
        amount, quote = p.get("amount"), (p.get("quote") or "").strip()
        label = (p.get("label") or "").strip() or None
        reason = None
        if not plausible(amount):
            reason = f"amount {amount!r} outside {MIN_PRICE:g}-{MAX_PRICE:g}"
        elif not amount_in(quote, float(amount)):
            reason = f"{amount:g} is not written in its quote"
        elif haystack is not None and _norm(quote) not in haystack:
            reason = "quote not found in the source"
        if reason:
            rejected.append({"amount": amount, "quote": quote, "why": reason})
            continue
        key = (label, float(amount))
        if key in seen:
            continue
        seen.add(key)
        entry = {"label": label, "amount": float(amount), "quote": quote}
        if p.get("from"):
            entry["from"] = str(p["from"]).strip().lower()
        kept.append(entry)
    return {
        "prices": kept, "confidence": confidence,
        "as_of": (raw.get("as_of") or "").strip() or None,
        "board_text": (raw.get("board_text") or "").strip(),
        "rejected": rejected,
    }


def current_read(read: Optional[Mapping], job: Mapping) -> Optional[dict]:
    """The read to publish for a job: fresh if it is, else the last good one.

    A read goes stale when its input or prompt changed. Dropping it until it is
    redone would make prices vanish whenever the model is unavailable (a usage
    limit, say), so the older read stays in use. For text it must still hold
    against the text as it is now: a price whose quote is gone is dropped.
    """
    if not read:
        return None
    if read.get("hash") == job["hash"] or job.get("text") is None:
        return read
    haystack = _norm(job["text"])
    kept = [p for p in read.get("prices", []) if _norm(p["quote"]) in haystack]
    return {**read, "prices": kept}


def usable(read: Mapping) -> bool:
    return bool(read.get("prices")) and \
        CONFIDENCE_RANK[read.get("confidence", "low")] >= CONFIDENCE_RANK[MIN_CONFIDENCE]


def digest(*parts: str) -> str:
    """What a read was made from; a cached read is redone when this changes."""
    h = hashlib.sha1(f"v{PROMPT_VERSION}".encode())
    for p in parts:
        h.update(b"\0" + (p or "").encode("utf-8"))
    return h.hexdigest()[:12]


# ---------------------------------------------------------------------------
# What to read
# ---------------------------------------------------------------------------
def storefront_jobs(posts: Iterable[Post], labels: Iterable[Mapping]) -> List[dict]:
    """A photo of each storefront image: any may carry a price board."""
    by_post = storefront_images(labels)
    jobs = []
    for post in posts:
        for img in by_post.get(post.post_id, []):
            jobs.append({
                "id": f"img:{img['image_id']}", "source": SOURCE_STOREFRONT,
                "post_key": post.key, "image_id": img["image_id"],
                "path": img["local_path"],
                "hash": digest(img["image_id"], "image", IMAGE_PROMPT),  # a new prompt re-reads photos only
                "prompt": IMAGE_PROMPT,
            })
    return jobs


def post_jobs(posts: Iterable[Post]) -> List[dict]:
    """Each post whose text or comments show a price."""
    jobs = []
    for post in posts:
        text = post_text(post)
        if not has_price(text):
            continue
        jobs.append({
            "id": f"post:{post.key}", "source": SOURCE_POST, "post_key": post.key,
            "text": text, "hash": digest(text, POST_PROMPT),
            "prompt": POST_PROMPT + "\n\n---\n" + text,
        })
    return jobs


def press_jobs(press: Mapping[str, List[dict]], stalls: Mapping[str, Mapping],
               articles: Mapping[str, Mapping]) -> List[dict]:
    """Each (stall, article) pair press.py matched whose relevant text shows a price."""
    jobs = []
    for key, entries in press.items():
        stall = stalls.get(key)
        if not stall:
            continue
        for e in entries:
            art = articles.get(e["url"])
            if not art:
                continue
            excerpt = press_excerpt(art["text"], stall["patterns"], e.get("focus", False))
            if not has_price(excerpt):
                continue
            body = f"Title: {art['title']}\n\n{excerpt}"
            jobs.append({
                "id": f"press:{e['url']}|{key}", "source": SOURCE_PRESS, "stall_key": key,
                "stall": stall["name"], "url": e["url"], "title": art["title"],
                "source_name": e.get("source_name") or e.get("source"),
                "date": e["date"], "text": body, "hash": digest(key, body, PRESS_PROMPT),
                "prompt": PRESS_PROMPT.format(stall=stall["name"]) + "\n\n---\n" + body,
            })
    return jobs


def run_jobs(jobs: List[dict], reads: dict, reader: Reader, limit=None, save=None,
             log=print, workers=4) -> int:
    """Read every job not already cached (or whose input changed); fill `reads`."""
    todo = [j for j in jobs if reads.get(j["id"], {}).get("hash") != j["hash"]]
    if limit is not None:
        todo = todo[:limit]

    stop = threading.Event()  # set by a usage limit: more calls would only fail

    def attempt(job):
        if stop.is_set():
            return job, None, "skipped (usage limit reached)"
        try:
            if job["source"] == SOURCE_STOREFRONT:
                if not os.path.exists(job["path"]):
                    return job, None, "image file missing"
                raw = reader.image(job["path"], job["prompt"])
            else:
                raw = reader.text(job["prompt"])
            return job, raw, None
        except Exception as e:  # one bad read or a rate limit must not lose the run
            if LIMIT_HIT.search(str(e)):
                stop.set()
            return job, None, f"{type(e).__name__}: {e}"

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for n, (job, raw, error) in enumerate(pool.map(attempt, todo), 1):
            if error:
                if not error.startswith("skipped"):
                    log(f"  ✗ [{n}/{len(todo)}] {job['id'][:70]}: {error}")
                continue
            result = check_read(raw, job.get("text") if job["source"] != SOURCE_STOREFRONT else None)
            reads[job["id"]] = {"hash": job["hash"], **result}
            shown = ", ".join(f"{p['label'] + ' ' if p['label'] else ''}${p['amount']:g}"
                              for p in result["prices"]) or "no price"
            mark = "✓" if usable(result) else "·"
            log(f"  {mark} [{n}/{len(todo)}] {job['id'][:50]}: {shown} ({result['confidence']})"
                + (f"  [{len(result['rejected'])} rejected]" if result["rejected"] else ""))
            if save and n % 10 == 0:
                save(reads)
    if save:
        save(reads)
    if stop.is_set():
        log("  ! Stopped early: the model's usage limit was reached. Nothing is lost; "
            "run again later and it carries on from here.")
    return len(todo)


# ---------------------------------------------------------------------------
# Dating and assembling observations
# ---------------------------------------------------------------------------
def _date(dt: Optional[datetime]) -> Optional[str]:
    return dt.date().isoformat() if dt else None


def stall_of(post_key: str, names_by_post: Mapping[str, List[dict]],
             image_id: Optional[str] = None) -> Optional[dict]:
    """The stall a post (or one of its photos) is about: {"key", "name"} or None.

    A photo's own sign wins; otherwise the first real name the post carries.
    """
    records = names_by_post.get(post_key, ())
    ordered = [r for r in records if image_id and r.get("image_id") == image_id] + list(records)
    for r in ordered:
        key = stall_key(r["name"])
        if key and not is_generic(r["name"]) and not _looks_like_address(r["name"]):
            return {"key": key, "name": r["name"]}
    return None


def build_observations(reads: Mapping[str, dict], jobs: Iterable[Mapping], posts: Iterable[Post],
                       names_by_post: Mapping[str, List[dict]]) -> List[dict]:
    """One observation per source that states prices: what, where from, and when.

    `jobs` give each cached read its context (source, post or article).
    Newest first; undated last.
    """
    by_key = {p.key: p for p in posts}
    out = []
    for job in jobs:
        read = current_read(reads.get(job["id"]), job)
        if not read or not usable(read):
            continue
        base = {
            "id": job["id"], "source": job["source"], "confidence": read["confidence"],
            "as_of": read.get("as_of"),
        }
        if job["source"] == SOURCE_PRESS:
            out.append({**base, "stall_key": job["stall_key"], "stall": job["stall"],
                        "post_key": None, "date": job["date"], "date_precision": "day",
                        "url": job["url"], "title": job["title"], "source_name": job["source_name"],
                        "prices": _public(read["prices"]), "board_text": ""})
            continue
        post = by_key.get(job["post_key"])
        if not post:
            continue
        stall = stall_of(post.key, names_by_post, job.get("image_id")) or {}
        common = {**base, "stall_key": stall.get("key"), "stall": stall.get("name"),
                  "post_key": post.key, "url": post.post_link, "title": None, "source_name": None}
        if job.get("image_id"):
            common["image_id"] = job["image_id"]  # which photo of the post: output/images/<image_id>.jpg
        if job["source"] == SOURCE_STOREFRONT:
            out.append({**common, "date": _date(post.created_at),
                        "date_precision": post.created_precision,
                        "prices": _public(read["prices"]), "board_text": read.get("board_text", "")})
            continue
        # A post read can find prices in the post and in several comments, each with its own date.
        groups = defaultdict(list)
        for p in read["prices"]:
            groups[p.get("from") or "post"].append(p)
        for origin, prices in groups.items():
            m = re.fullmatch(r"comment\s+(\d+)", origin)
            comment = post.comments[int(m.group(1)) - 1] if m and 0 < int(m.group(1)) <= len(post.comments) else None
            if comment:
                when, prec, kind, oid = comment.created_at or post.created_at, \
                    comment.created_precision or post.created_precision, SOURCE_COMMENT, f"{job['id']}#{origin}"
            else:
                when, prec, kind, oid = post.created_at, post.created_precision, SOURCE_POST, job["id"]
            out.append({**common, "id": oid, "source": kind, "date": _date(when),
                        "date_precision": prec, "prices": _public(prices), "board_text": ""})
    out = [o for o in out if o["prices"]]  # every price may have been a bare version or a set
    return sorted(out, key=lambda o: (o["date"] is None, _neg(o["date"] or ""), -SOURCE_RANK[o["source"]]))


# Labels of prices that are not the usual plate: a bare version, a set, a party tray, a promotion.
NOT_THE_USUAL_PLATE = re.compile(
    r"kosong|只有面|no (?:ingredient|topping)|noodles? only|plain noodles?|set meal|combo|"
    r"party|tray|promo|\bset\b", re.I)


def _public(prices: Iterable[Mapping]) -> List[dict]:
    """The prices to publish: the model is asked to leave out bare versions, sets and
    promotions, and this drops any that still came back (read before it was asked)."""
    return [{"label": p["label"], "amount": p["amount"], "quote": p["quote"]} for p in prices
            if not NOT_THE_USUAL_PLATE.search(p["label"] or "")]


def _neg(date: str) -> str:
    """Sort key putting newer ISO dates first inside an ascending sort."""
    return "".join(chr(0x7e - ord(c)) if c.isdigit() else c for c in date)


def latest(observations: Iterable[Mapping], multi_outlet: bool = False) -> Optional[dict]:
    """The observation to treat as a stall's current price.

    The newest dated one, except that a more trusted source (press over photo
    over post over comment) within RANK_WINDOW_DAYS of it wins: a fresh press
    price outranks a photo from the same month, but not a photo a year newer.
    For a stall with several outlets (`multi_outlet`) a photo of this outlet
    outranks press, which cannot say which outlet it means. A post or comment
    is current only when no press or photo is within BOARD_WINDOW_DAYS of it.
    """
    rank = OUTLET_RANK if multi_outlet else SOURCE_RANK
    dated = [o for o in observations if o.get("date")]
    if not dated:
        return None
    # A post or comment gives one portion's price ("$8 for a medium"), not a price list.
    # It can stand in only where no press or board is as recent as BOARD_WINDOW_DAYS.
    boards = [o for o in dated if o["source"] in (SOURCE_PRESS, SOURCE_STOREFRONT)]
    if boards and (datetime.fromisoformat(max(o["date"] for o in dated))
                   - datetime.fromisoformat(max(o["date"] for o in boards))).days <= BOARD_WINDOW_DAYS:
        dated = boards
    newest = max(o["date"] for o in dated)
    top = datetime.fromisoformat(newest)
    close = [o for o in dated if (top - datetime.fromisoformat(o["date"])).days <= RANK_WINDOW_DAYS]
    return max(close, key=lambda o: (rank[o["source"]], o["date"]))


# ---------------------------------------------------------------------------
# Auditing the result
# ---------------------------------------------------------------------------
def audit(observations: Iterable[Mapping], posts: Iterable[Post],
          articles: Mapping[str, Mapping], today: Optional[datetime] = None) -> Dict[str, List[str]]:
    """Check the published observations against the original sources.

    Independent of the read-time checks, and run on every build: a quote must
    still be in the full source text (not the excerpt the model saw), its amount
    in the quote, a press date must be the article's, and every observation
    needs a link and a date. Returns {problem: [observation ids]}; {} is clean.
    """
    by_key = {p.key: p for p in posts}
    today = today or datetime.now()
    bad = defaultdict(list)
    for o in observations:
        oid = o["id"]
        if not str(o.get("url") or "").startswith("http"):
            bad["no source link"].append(oid)
        if o["source"] == SOURCE_PRESS and not (o.get("title") and o.get("source_name")):
            bad["press without title or outlet"].append(oid)
        if o["source"] == SOURCE_STOREFRONT and not o.get("image_id"):
            bad["photo without an image id"].append(oid)
        if not o.get("date"):
            bad["undated"].append(oid)
        elif datetime.fromisoformat(o["date"]) > today:
            bad["dated in the future"].append(oid)
        source = None
        if o["source"] == SOURCE_PRESS:
            art = articles.get(o["url"])
            if not art:
                bad["article missing from the press cache"].append(oid)
            else:
                source = art["text"]
                if art["date"][:10] != o["date"]:
                    bad["press date is not the article's"].append(oid)
        elif o["source"] in (SOURCE_POST, SOURCE_COMMENT):
            post = by_key.get(o["post_key"])
            if not post:
                bad["post missing"].append(oid)
            else:
                source = "\n".join([post.text, *(c.text for c in post.comments)])
        for p in o["prices"]:
            if not plausible(p["amount"]):
                bad["implausible amount"].append(oid)
            if not amount_in(p["quote"], p["amount"]):
                bad["amount not in its quote"].append(oid)
            if source is not None and _norm(p["quote"]) not in _norm(source):
                bad["quote not in the source"].append(oid)
    return dict(bad)


# ---------------------------------------------------------------------------
# Loading for the map
# ---------------------------------------------------------------------------
def load_prices(path: str = PRICES_FILE) -> List[dict]:
    """Observations, newest first. [] if the step hasn't run."""
    return load_json(path, {}).get("observations", []) if os.path.exists(path) else []


def prices_for_place(stalls: Iterable[Mapping], post_keys: Iterable[str],
                     observations: Iterable[Mapping], multi_outlet: Iterable[str] = (),
                     aliases: Optional[Mapping[str, str]] = None) -> dict:
    """Prices for one place: {"current": [obs, ...], "history": [obs, ...]}.

    Press is about a stall wherever it trades, so it goes by stall. A photo or
    post is about one outlet (a chain's prices differ), so it goes by post.
    `history` is everything, newest first. `current` is one observation per
    stall (see `latest`), because a hawker centre's stalls price independently;
    a place with one stall, or none, has a single current price. `multi_outlet`
    are the stall keys trading at more than one place (see `latest`).
    """
    multi_outlet = set(multi_outlet)
    stalls, observations = list(stalls), list(observations)
    # One stall can be keyed two ways ("Prawn Mee" / "Prawn Mei"); see fold_prefix_keys.
    canon = fold_prefix_keys([stall_key(s["name"]) for s in stalls]
                             + [o.get("stall_key") for o in observations])
    canon = {k: (aliases or {}).get(v, v) for k, v in canon.items()}  # names the overrides say are one stall
    key_of = lambda o: canon.get(o.get("stall_key"), o.get("stall_key"))
    shown = {}
    for s in stalls:
        k = stall_key(s["name"])
        shown.setdefault(canon.get(k, k), s["name"])
    posts = set(post_keys)
    # A post's stall name is a guess at a label; show it only when it is a stall this place lists.
    mine = [{**o, "stall": shown.get(key_of(o))}
            for o in observations
            if (o["source"] == SOURCE_PRESS and key_of(o) in shown)
            or (o["source"] != SOURCE_PRESS and o.get("post_key") in posts)]
    groups = defaultdict(list)
    for o in mine:
        groups[o["stall"] if len(shown) > 1 else None].append(o)
    current = [c for c in (latest(g, any(o.get("stall_key") in multi_outlet or key_of(o) in multi_outlet for o in g))
                           for g in groups.values()) if c]
    current.sort(key=lambda o: o["date"], reverse=True)
    return {"current": current, "history": mine}


def attach_press_prices(entries: Iterable[Mapping], observations: Iterable[Mapping],
                        canon: Optional[Mapping[str, str]] = None) -> List[dict]:
    """Press entries (press.press_for_place) with the prices each article quoted.

    An entry gains "prices": [{"label", "amount"}] when the pipeline read prices
    for that stall in that article, so the map can show "Seen in Eatbook, Oct
    2026: $6 / $10" beside the article. Entries with no price are returned as is.
    """
    canon = canon or {}
    root = lambda k: canon.get(k, k)
    quoted = {(o["url"], root(o.get("stall_key"))): o["prices"]
              for o in observations if o["source"] == SOURCE_PRESS}
    out = []
    for e in entries:
        found = quoted.get((e["url"], root(stall_key(e.get("stall") or ""))))
        out.append({**e, "prices": [{"label": p["label"], "amount": p["amount"]} for p in found]}
                   if found else dict(e))
    return out


INDEX_MIN_YEAR_N = 3     # a year with fewer board readings is not shown
INDEX_MATCH_DAYS = 300   # two readings of one stall must be this far apart to count as "then vs now"
INDEX_MIN_PAIRS = 3      # a size with fewer matched stalls shows no then-vs-now figure
SIZES = ("S", "M", "L")

_SIZE_WORDS = ((re.compile(r"x+tra|extra|\bxl\b", re.I), None),  # extra large: not comparable, skipped
               (re.compile(r"\bsmall|\bs\b|smallest|小", re.I), "S"),
               (re.compile(r"\bmedium|\bm\b|\bregular|中", re.I), "M"),
               (re.compile(r"\blarge|\bl\b|\bbig(?!\s*prawn)|\bbigger|大", re.I), "L"))


def size_of(label: Optional[str]) -> Optional[str]:
    """S, M or L when a price's own label names a size, else None."""
    for pattern, size in _SIZE_WORDS:
        if pattern.search(label or ""):
            return size
    return None


def portions(o: Mapping) -> Dict[str, float]:
    """{"S": amount, "M": amount, "L": amount} for the sizes a reading prices.

    A label that names a size ("Small", "M", 大) is taken as it says. Most boards
    print bare numbers, so a list with no size labels is read by position: boards
    list smallest first (57 of 58 labelled lists do), so three prices are S/M/L and
    two are S and L (of the labelled two-price lists, 12 are small/large and 5
    small/medium). Longer lists mix in extras and sets and are not guessed at.
    """
    items = [(size_of(p["label"]), p["amount"]) for p in o["prices"]]
    named = {size: amount for size, amount in items if size}
    if named:
        return named
    amounts = [a for _, a in items]
    if len(amounts) == 3:
        return dict(zip(SIZES, amounts))
    if len(amounts) == 2:
        return {"S": amounts[0], "L": amounts[1]}
    return {}


def _entry(o: Mapping) -> float:
    """A reading's entry price: its cheapest regular portion."""
    return min(p["amount"] for p in o["prices"])


def _median(values: List[float]) -> float:
    v = sorted(values)
    mid = len(v) // 2
    return v[mid] if len(v) % 2 else round((v[mid - 1] + v[mid]) / 2, 2)


def _view(price_of, current: List[Mapping], boards: List[Mapping], need_pairs: int = 1) -> Optional[dict]:
    """now / by_year / matched for one measure. `price_of(reading)` is the amount that
    measure takes from a reading, or None when the reading does not price it."""
    amounts = sorted(a for a in (price_of(o) for o in current) if a is not None)
    if not amounts:
        return None
    n = len(amounts)
    q = lambda f: amounts[min(n - 1, int(f * n))]
    buckets = defaultdict(int)
    for a in amounts:
        buckets[min(int(a), 9)] += 1  # $9 and up share a bucket
    years = defaultdict(list)
    per_stall = defaultdict(list)
    for o in boards:
        a = price_of(o)
        if a is None:
            continue
        years[o["date"][:4]].append(a)
        if o.get("stall_key"):
            per_stall[o["stall_key"]].append((o, a))
    by_year = [{"year": y, "median": _median(v), "n": len(v)}
               for y, v in sorted(years.items()) if len(v) >= INDEX_MIN_YEAR_N]
    pairs = []
    for key, obs in per_stall.items():
        obs.sort(key=lambda t: t[0]["date"])
        (a, fa), (b, fb) = obs[0], obs[-1]
        if (datetime.fromisoformat(b["date"]) - datetime.fromisoformat(a["date"])).days >= INDEX_MATCH_DAYS:
            pairs.append({"stall": b.get("stall") or key, "from_date": a["date"], "from": fa,
                          "to_date": b["date"], "to": fb})
    pairs.sort(key=lambda p: p["from_date"])
    matched = None
    if len(pairs) >= need_pairs:
        rises = [(p["to"] - p["from"]) / p["from"] * 100 for p in pairs]
        matched = {"n": len(pairs), "median_from": _median([p["from"] for p in pairs]),
                   "median_to": _median([p["to"] for p in pairs]),
                   "median_change_pct": round(_median(rises)),
                   "same_or_higher": sum(1 for p in pairs if p["to"] >= p["from"]),
                   "pairs": pairs}
    return {"now": {"n": n, "median": _median(amounts), "q1": q(0.25), "q3": q(0.75),
                    "min": amounts[0], "max": amounts[-1],
                    "histogram": [{"from": k, "n": buckets[k]} for k in sorted(buckets)]},
            "by_year": by_year, "matched": matched}


def price_index(current: Iterable[Mapping], observations: Iterable[Mapping]) -> Optional[dict]:
    """A price index for a plate of Hokkien mee, from what the pipeline found.

    `views` holds the same three measures for the *entry price* (the cheapest
    regular portion a stall lists) and for each size, S, M and L, so a small plate
    is compared with small plates and not with a large one:

    now      median, quartiles and spread of the stalls' current prices
             (`current`: one reading per stall, as prices_for_place picks it).
    by_year  median of dated press articles and storefront photos per year.
             Different stalls are read in different years, so this shows what was
             reported, not one basket repriced; years with fewer than
             INDEX_MIN_YEAR_N readings are left out.
    matched  the like-for-like figure: stalls read by press or photo at least
             INDEX_MATCH_DAYS apart, oldest vs newest, the same size both times.

    Sizes come from `portions` (labels, else position). Posts and comments are
    left out of by_year and matched: they give one portion's price, not a list.
    Returns None when there is nothing to say.
    """
    current = [o for o in current if o.get("prices")]
    dated = [o for o in observations if o.get("date") and o.get("prices")]
    boards = [o for o in dated if o["source"] in (SOURCE_PRESS, SOURCE_STOREFRONT)]
    entry = _view(_entry, current, boards)
    if not entry:
        return None
    views = {"entry": entry}
    for size in SIZES:
        v = _view(lambda o, size=size: portions(o).get(size), current, boards, INDEX_MIN_PAIRS)
        if v:
            views[size] = v
    return {"as_of": max((o["date"] for o in dated), default=None), "views": views,
            "sources": {src: sum(1 for o in dated if o["source"] == src)
                        for src in (SOURCE_PRESS, SOURCE_STOREFRONT, SOURCE_POST, SOURCE_COMMENT)}}


def price_summary(found: Optional[Mapping]) -> Optional[dict]:
    """The one-line price for a place's card: {"from", "to", "date", "date_precision", "source"}.

    `found` is prices_for_place's result. "from" is the lowest portion price
    (what a plain plate costs), the number people compare and filter by; "to"
    is the dearest portion on the same price list, or None when the list is a
    long menu of different products (more than MAX_SIZES prices), where a range
    would stretch up to the dearest deluxe dish. Where a place has several
    stalls, the cheapest one speaks for it. None when no current price is dated.
    """
    current = (found or {}).get("current") or []
    amounts = [(min(p["amount"] for p in o["prices"]), o) for o in current if o.get("prices")]
    if not amounts:
        return None
    low, o = min(amounts, key=lambda a: (a[0], _neg(a[1]["date"] or "")))
    top = max(p["amount"] for p in o["prices"])
    return {"from": low, "to": top if len(o["prices"]) <= MAX_SIZES else None, "date": o["date"],
            "date_precision": o["date_precision"], "source": o["source"]}


# ---------------------------------------------------------------------------
# Running it
# ---------------------------------------------------------------------------
def load_press_jobs() -> List[dict]:
    """Press jobs from press.json and the article cache ([] if either is missing)."""
    from mentions import read_mentions
    import press as press_mod
    if not (os.path.exists(PRESS_FILE) and os.path.exists(PRESS_CACHE_FILE)):
        return []
    names = load_stall_names()
    shown = press_mod.displayed_stall_keys(names, read_mentions(press_mod.MENTIONS_FILE))
    config = press_mod.load_sources()
    stalls = press_mod.stalls_from_names(names, config.get("aliases"), only=shown)
    articles = press_mod.load_cache(PRESS_CACHE_FILE)["articles"]
    return press_jobs(press_mod.load_press(PRESS_FILE), stalls, articles)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--posts", default=POSTS_FILE)
    ap.add_argument("--labels", default=LABELS_FILE)
    ap.add_argument("--reads", default=READS_FILE)
    ap.add_argument("--output", default=PRICES_FILE)
    ap.add_argument("--only", choices=[SOURCE_PRESS, SOURCE_STOREFRONT, SOURCE_POST],
                    help="read just one kind of source")
    ap.add_argument("--backend", choices=["cli", "api"], default="cli")
    ap.add_argument("--image-model", help=f"default: {IMAGE_MODEL} (cli) or {API_IMAGE_MODEL} (api)")
    ap.add_argument("--text-model", help=f"default: {TEXT_MODEL} (cli) or {API_TEXT_MODEL} (api)")
    ap.add_argument("--workers", type=int, default=4, help="parallel reads")
    ap.add_argument("--limit", type=int, help="read at most this many new sources")
    ap.add_argument("--dry-run", action="store_true", help="count what would be read; no model calls")
    ap.add_argument("--no-read", action="store_true", help="rebuild from the cache only")
    ap.add_argument("--report", action="store_true", help="print every observation for review")
    args = ap.parse_args(argv)

    posts = load_posts(args.posts)
    labels = load_json(args.labels, None)
    if labels is None:
        sys.exit(f"Error: {args.labels} not found. Run classify first.")
    jobs = {
        SOURCE_PRESS: load_press_jobs(),
        SOURCE_STOREFRONT: storefront_jobs(posts, labels),
        SOURCE_POST: post_jobs(posts),
    }
    reads = load_json(args.reads, {})
    pending = {k: sum(1 for j in v if reads.get(j["id"], {}).get("hash") != j["hash"])
               for k, v in jobs.items()}
    print("To read (new or changed): " + ", ".join(
        f"{k} {pending[k]}/{len(v)}" for k, v in jobs.items()))
    if args.dry_run:
        return

    if not (args.dry_run or args.no_read):
        reader = Reader(args.backend, args.image_model, args.text_model)
        left = args.limit
        for kind in ([args.only] if args.only else [SOURCE_PRESS, SOURCE_STOREFRONT, SOURCE_POST]):
            if not pending[kind] or left == 0:
                continue
            print(f"Reading {kind}…")
            done = run_jobs(jobs[kind], reads, reader, left, workers=args.workers,
                            save=lambda r: save_json(args.reads, r))
            left = None if left is None else left - done

    names = load_stall_names()
    observations = build_observations(
        reads, [j for v in jobs.values() for j in v], posts, names)
    save_json(args.output, {"generated_at": datetime.now().astimezone().isoformat(),
                            "observations": observations})
    by_source = defaultdict(int)
    for o in observations:
        by_source[o["source"]] += 1
    undated = sum(1 for o in observations if not o["date"])
    print(f"{len(observations)} price observations ({dict(by_source)}), "
          f"{undated} undated → {args.output}")

    from press import load_cache
    articles = load_cache(PRESS_CACHE_FILE)["articles"] if os.path.exists(PRESS_CACHE_FILE) else {}
    problems = audit(observations, posts, articles)
    if problems:
        print("AUDIT: " + "; ".join(f"{len(v)} {k}" for k, v in problems.items()))
        for k, v in problems.items():
            print(f"  {k}: {', '.join(i[:60] for i in v[:3])}{' …' if len(v) > 3 else ''}")
    else:
        print(f"Audit clean: every quote is in its source and every observation has a link and a date.")

    if args.report:
        for o in observations:
            who = o.get("stall") or o.get("post_key") or "?"
            print(f"\n{o['date'] or 'undated'} [{o['source']}] {who}"
                  f"  ({o['confidence']}{', as of ' + o['as_of'] if o['as_of'] else ''})")
            for p in o["prices"]:
                print(f"    {p['label'] or '-':<14} ${p['amount']:g}   “{p['quote'][:90]}”")
            if o.get("board_text"):
                print(f"    board: {o['board_text'][:160]}")
            print(f"    {o['url']}")


if __name__ == "__main__":
    main()
