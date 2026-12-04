"""Find the stall name for each post: from its text, or by reading its photos.

Pipeline position:  extract -> images -> classify -> names -> map

For every post this records the stall names found in its text (the same
guesses locations.py makes) and, for posts with no text name, reads the
signage in the images the classifier labelled "storefront" using a vision
model. map_posts.py feeds the sign names into geocoding as explicit
candidates.

Usage:
    python extractor/stall_names.py [--limit 20] [--model MODEL] [--dry-run]

Two ways to read an image (--backend):
    cli  (default) runs the `claude` CLI, so it uses your Claude Code login and
         needs no API key. The binary is found via $CLAUDE_BIN, PATH, or the
         VS Code extension.
    api  calls the Anthropic API directly; needs ANTHROPIC_API_KEY, or
         `anthropic = {"api_key": "..."}` in secrets/secrets.py.

Output:
    output/derived/stall_names.json   one record per post, read by map_posts.py
    output/derived/sign_reads.json    cache of every image read (resumable)
"""

import argparse
import base64
import glob
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from collections import Counter, defaultdict
from typing import Dict, Iterable, List, Mapping, Optional

from locations import stall_name_guesses
from posts import Post, load_posts

POSTS_FILE = "output/group_posts.json"
LABELS_FILE = "output/image_labels.json"
READS_FILE = "output/derived/sign_reads.json"
NAMES_FILE = "output/derived/stall_names.json"
DEFAULT_MODEL = "claude-haiku-5-5"
CLI_MODEL = "haiku"  # the CLI takes an alias

SOURCE_TEXT = "text"
SOURCE_SIGN = "sign"

# A sign read below this is kept in the cache but never used as a name.
CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}
MIN_CONFIDENCE = "medium"

PROMPT = (
    "This photo was posted in a Singapore Hokkien Mee (fried prawn noodle) "
    "food group. If a stall or shop sign is legible, report the stall's "
    "name exactly as written. Report only text you can actually read on a "
    "sign, banner, menu board or receipt; never guess from the look of the "
    "food or the building. If several names appear, pick the stall's own "
    "name, not a hawker centre, brand of sauce or drink sponsor. If the sign "
    "shows the stall's name in both English letters and Chinese characters, "
    "report both as 'ENGLISH NAME / 中文名', for example 'FIRE MONKEY / 火候福建面'; "
    "never drop the English name when one is printed. A dish line such as "
    "'Hokkien Mee', 'Fried Hokkien Prawn Noodle' or '炒福建虾面' is not the "
    "name on its own. But when a logo or brand name sits on the same sign as a "
    "dish line (beside or beneath it), report them together as printed, for "
    "example 'Mdm Zhang Fried Hokkien Mee' (logo 'Mdm Zhang' beside 'FRIED "
    "HOKKIEN MEE') or 'YOU FU Fried Hokkien Prawn Noodle / 友富福建面'. If nothing "
    "legible names the stall, return a null name."
)

TOOL = {
    "name": "report_stall_name",
    "description": "Report the stall name read from the photo, if any.",
    "input_schema": {
        "type": "object",
        "properties": {
            "name": {
                "type": ["string", "null"],
                "description": "Stall name as written on the sign; null if none is legible.",
            },
            "confidence": {
                "type": "string",
                "enum": ["high", "medium", "low"],
                "description": "high = clearly legible; low = partly obscured or unsure.",
            },
            "evidence": {
                "type": "string",
                "description": "Where the text appears, e.g. 'signboard above the stall'.",
            },
        },
        "required": ["name", "confidence", "evidence"],
    },
}


# ---------------------------------------------------------------------------
# Reading one image
# ---------------------------------------------------------------------------
def read_sign(client, image_path: str, model: str = DEFAULT_MODEL) -> dict:  # partial(read_sign, client)(path)
    """Ask the vision model for the stall name on one image.

    Returns {"name": str|None, "confidence": str, "evidence": str}.
    `client` is anything with an Anthropic-style `messages.create`.
    """
    media_type = mimetypes.guess_type(image_path)[0] or "image/jpeg"
    with open(image_path, "rb") as f:
        data = base64.standard_b64encode(f.read()).decode("ascii")
    response = client.messages.create(
        model=model,
        max_tokens=300,
        tools=[TOOL],
        tool_choice={"type": "tool", "name": TOOL["name"]},
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {
                    "type": "base64", "media_type": media_type, "data": data}},
                {"type": "text", "text": PROMPT},
            ],
        }],
    )
    for block in response.content:
        if getattr(block, "type", None) == "tool_use":
            return normalise_read(block.input)
    return {"name": None, "confidence": "low", "evidence": "no tool result"}


def find_claude_bin() -> Optional[str]:
    """The claude CLI: $CLAUDE_BIN, then PATH, then the VS Code extension."""
    found = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
    if found:
        return found
    pattern = os.path.expanduser(
        "~/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude")
    candidates = sorted(glob.glob(pattern))  # newest version sorts last
    return candidates[-1] if candidates else None


def read_sign_cli(image_path: str, model: str = CLI_MODEL, claude_bin: str = "claude",
                  workdir: Optional[str] = None, timeout: int = 180) -> dict:
    """Same as read_sign, but through `claude -p` with the Read tool.

    Run from an empty `workdir` with no MCP servers or skills: otherwise every
    call loads this project's whole context (measured ~$0.38 a call against
    ~$0.002 stripped down).
    """
    image_path = os.path.abspath(image_path)
    proc = subprocess.run(
        [claude_bin, "-p", "--model", model,
         "--tools", "Read", "--allowedTools", "Read",
         "--add-dir", os.path.dirname(image_path),
         "--strict-mcp-config", "--disable-slash-commands",
         "--setting-sources", "user", "--no-session-persistence",
         "--output-format", "json",
         "--json-schema", json.dumps(TOOL["input_schema"]),
         f"Read the image file {image_path}.\n\n{PROMPT}"],
        capture_output=True, text=True, cwd=workdir, timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        raise RuntimeError(f"claude CLI gave no JSON (exit {proc.returncode}): "
                           f"{(proc.stderr or proc.stdout)[:200]}")
    if out.get("is_error") or not out.get("structured_output"):
        raise RuntimeError(f"claude CLI error: {str(out.get('result'))[:200]}")
    return normalise_read(out["structured_output"])


def normalise_read(raw: Mapping) -> dict:
    name = (raw.get("name") or "").strip() or None
    confidence = raw.get("confidence")
    if confidence not in CONFIDENCE_RANK:
        confidence = "low"
    return {"name": name, "confidence": confidence,
            "evidence": (raw.get("evidence") or "").strip()}


# ---------------------------------------------------------------------------
# Choosing what to read, and combining the reads
# ---------------------------------------------------------------------------
def storefront_images(labels: Iterable[Mapping]) -> Dict[str, List[Mapping]]:
    """post_id -> that post's storefront-labelled images."""
    out = defaultdict(list)
    for item in labels:
        if item.get("image_type") == "storefront" and item.get("post_id"):
            out[item["post_id"]].append(item)
    return out


def text_names(post: Post) -> List[str]:
    return stall_name_guesses(post.text)


def posts_needing_sign_read(posts: Iterable[Post], by_post: Mapping) -> List[Post]:
    """Posts with a storefront photo and no stall name in their text.

    "Blk 68 Geylang Bahru" or "Block 90 Whampoa Drive" in the text is a place,
    not a stall, so such a post still needs its signboard read."""
    return [p for p in posts if p.post_id in by_post
            and not any(not _looks_like_address(n) and not is_generic(n) for n in text_names(p))]


_GENERIC_WORDS = {"hokkien", "hokkian", "hokkein", "mee", "mie", "mi", "prawn", "fried",
                  "noodle", "noodles", "sg", "singapore", "stall", "the", "&", "and"}


def real_names() -> set:
    """Names that look generic but are a real stall's sign ("Singapore Fried
    Hokkien Mee", stall #32 at Whampoa Makan Place), from "real_names" in
    location_overrides.json."""
    path = os.path.join(os.path.dirname(__file__), "location_overrides.json")
    with open(path, encoding="utf-8") as f:
        return {n.casefold() for n in json.load(f).get("real_names", [])}


_REAL_NAMES = real_names()


def is_generic(name: str) -> bool:
    """"Hokkian Mie" or "SG Hokkien Prawn Mee" name a dish, not a stall."""
    if name.casefold().strip() in _REAL_NAMES:
        return False
    return all(w in _GENERIC_WORDS for w in name.casefold().split())


def usable(read: Mapping) -> bool:
    return (
        bool(read.get("name"))
        and not is_generic(read["name"])
        and CONFIDENCE_RANK[read["confidence"]] >= CONFIDENCE_RANK[MIN_CONFIDENCE]
    )


def build_records(
    posts: Iterable[Post], by_post: Mapping, reads: Mapping[str, dict]
) -> List[dict]:
    """One record per post that has any name, text names first."""
    records = []
    for post in posts:
        names = [{"name": n, "source": SOURCE_TEXT} for n in text_names(post)]
        signs = [
            (reads[img["image_id"]], img["image_id"])
            for img in by_post.get(post.post_id, [])
            if img["image_id"] in reads and usable(reads[img["image_id"]])
        ]
        # best read first; the earlier image wins a tie
        signs.sort(key=lambda s: -CONFIDENCE_RANK[s[0]["confidence"]])
        seen = {n["name"].casefold() for n in names}
        for read, image_id in signs:
            if read["name"].casefold() in seen:
                continue
            seen.add(read["name"].casefold())
            names.append({
                "name": read["name"], "source": SOURCE_SIGN,
                "confidence": read["confidence"], "image_id": image_id,
                "evidence": read["evidence"],
            })
        if names:
            records.append({"post_key": post.key, "names": names})
    return records


# ---------------------------------------------------------------------------
# Consolidating names for display
# ---------------------------------------------------------------------------
# Words in a venue's address that say nothing about which stall is meant.
_VENUE_WORDS = {"market", "food", "centre", "center", "hawker", "complex", "court",
                "road", "rd", "street", "st", "avenue", "ave", "block", "blk",
                "and", "at"}
_CJK_RE = re.compile(r"[\u3400-\u9fff]+")
_LATIN_RE = re.compile(r"[a-z0-9']+")
MAX_STALLS = 3
MIN_EXTRA_COUNT = 2  # beyond the top stall, a name needs this many posts


def _tokens(name: str) -> List[str]:
    """Lowercase Latin words of a name, minus the words every stall shares."""
    if name.casefold().strip() in _REAL_NAMES:
        return _LATIN_RE.findall(name.casefold())
    return [w for w in _LATIN_RE.findall(name.casefold()) if w not in _GENERIC_WORDS]


def stall_key(name: str) -> Optional[str]:
    """Grouping key: spelling variants of one stall collapse to the same key.

    "Chuan Fried Hokkien Prawn Mee", "Chuan Hokkien Mee" -> "chuan";
    "AhJie" / "Ah Jie Hokkien Mee" -> "ahjie". A bilingual name keys on its
    Latin part; a Chinese-only name keys on its characters. None = no key.
    """
    latin = "".join(_tokens(name))
    if latin:
        return latin
    cjk = "".join(_CJK_RE.findall(name))
    return cjk or None


_PLACE_WORDS = {"centre", "center", "court", "kopitiam", "blk", "block", "hawker", "ave", "st"}


def _looks_like_address(name: str, signboard: bool = False) -> bool:
    """An address or a place description ("Blk 844 Kopitiam", "HKM at ... Hawker
    Centre"), not a stall.

    A leading number marks an address in a post ("844 Tampines Street"), but a
    signboard that reads "618 HOKKIEN MEE" or 339 兴荣记 is a stall named after its
    block, so for a signboard read a leading number counts only when nothing
    else, no word or Chinese character, follows it."""
    n = name.casefold().strip()
    leading_number = n[:1].isdigit() and (not signboard or not re.search(r"[a-z\u4e00-\u9fff]", n))
    return (bool(re.search(r"\b\d{6}\b", n)) or leading_number
            or any(w in _PLACE_WORDS for w in _LATIN_RE.findall(n)))


_DISH_RE = re.compile(r"hokkien|hokkian|prawn\s+(mee|noodle)|福建", re.I)


def _is_venue(name: str, address: str) -> bool:
    """True when the name only repeats the place it is already shown under
    ("Golden Mile" at Golden Mile Food Centre)."""
    tokens = [w for w in _tokens(name) if w not in _VENUE_WORDS]
    if not tokens:
        return True
    address_words = set(_LATIN_RE.findall(address.casefold()))
    return all(w in address_words for w in tokens)


def _is_bilingual(name: str) -> bool:
    return bool(_CJK_RE.search(name)) and bool(re.search(r"[A-Za-z]{2,}", name))


def _display(spellings: Counter) -> str:
    """The spelling to show. A name printed in English and Chinese is shown with
    both ("FIRE MONKEY / 火候福建面") whenever any post gave it that way; among
    equals the commonest wins, ties preferring mixed case, then the longer one."""
    pool = {n: c for n, c in spellings.items() if _is_bilingual(n)} or spellings
    best = max(pool, key=lambda n: (pool[n], n != n.lower() and n != n.upper(), len(n)))
    latin = "".join(re.findall(r"[A-Za-z]", best))
    if latin and (latin.isupper() or latin.islower()) and (best.isascii() or latin.islower()):
        best = re.sub(r"[A-Za-z][A-Za-z' ]*", lambda m: m.group().title(), best) \
            if not best.isascii() else best.title()
    return best


FOLD_MIN_KEY = 5   # a key this short could be the start of an unrelated name
FOLD_MAX_EXTRA = 4  # letters a variant may add: "mei", "mi", "food"


def fold_prefix_keys(keys: Iterable[str]) -> Dict[str, str]:
    """Map each stall key to the key it is a misspelling of, at one place.

    A sign that reads "Tian Seng Fried Prawn Mei" keys as "tiansengmei", because
    "mei" is not one of the dish words stall_key strips, while the same stall
    spelt "Mee" keys as "tianseng". Within one place a key that only extends
    another by a few letters is that stall. Keys are folded into the shortest
    such key; the rest map to themselves.
    """
    roots, out = [], {}
    for key in sorted({k for k in keys if k}, key=len):
        root = next((r for r in roots if len(r) >= FOLD_MIN_KEY and key.isascii() and key.startswith(r)
                     and 0 < len(key) - len(r) <= FOLD_MAX_EXTRA), None)
        out[key] = root or key
        if root is None:
            roots.append(key)
    return out


def _join_chinese_spellings(spellings: Dict[str, Counter]) -> None:
    """Fold a Chinese-only spelling into the bilingual name that contains it:
    "何記" and "HO KEE / 何記" are one stall, but key differently."""
    bilingual = {k: sp for k, sp in spellings.items()
                 if any(_is_bilingual(n) for n in sp)}
    for key in [k for k in spellings if k not in bilingual and _CJK_RE.search(k)]:
        for target, sp in bilingual.items():
            chinese = "".join("".join(_CJK_RE.findall(n)) for n in sp if _is_bilingual(n))
            if key and key in chinese:
                sp.update(spellings.pop(key))
                break


def consolidate_stalls(names_per_post: Iterable[Iterable[Mapping]], address: str,
                       chains: Iterable[str] = (), same_stall: Optional[Iterable[Mapping]] = None) -> List[dict]:
    """The stalls to show for one place: [{"name", "count"}], commonest first.

    `names_per_post` has one list of name records per post at the place. A
    stall's count is the number of posts naming it. Names that are really an
    address, or only repeat the venue, are dropped; spelling variants merge.

    A chain named only in post text is dropped when a photo's sign at this
    place names another stall. Posts about "The Hokkien Mee Club" say "by
    Shiok" or "Shiok's founder", which is a reference to the chain, not a
    sighting of it; a signboard read of the chain here would still keep it.

    Two names that the "same_stall" override gives for this address are one
    stall, shown under the first name.
    """
    names_per_post = [list(p) for p in names_per_post]
    chains = list(chains)
    signed = {stall_key(n["name"]) for p in names_per_post for n in p
              if n.get("source") == SOURCE_SIGN and not is_chain(n["name"], chains)}
    signed.discard(None)
    chain_signed = {stall_key(n["name"]) for p in names_per_post for n in p
                    if n.get("source") == SOURCE_SIGN and is_chain(n["name"], chains)}
    # Stalls whose signboard names the dish here. Their other signboard spellings
    # ("Boon Keng / 文庆") are the same stall, not the market's own sign.
    dish_signed = {stall_key(n["name"]) for p in names_per_post for n in p
                   if n.get("source") == SOURCE_SIGN and n.get("confidence") == "high" and _DISH_RE.search(n["name"])}
    spellings = defaultdict(Counter)
    for post_names in names_per_post:
        keys_in_post = {}
        for n in post_names:
            name = n["name"].strip()
            key = stall_key(name)
            signboard = n.get("source") == SOURCE_SIGN and n.get("confidence") == "high"
            if not key or _looks_like_address(name, signboard) or is_generic(name):
                continue
            # A sign that names the dish is a stall ("Boon Keng Fried Hokkien Prawn Mee" at
            # Upper Boon Keng Market), not the market's own signboard.
            if _tokens(name) and _is_venue(name, address) and not (signboard and (_DISH_RE.search(name) or key in dish_signed)):
                continue
            if signed and is_chain(name, chains) and key not in chain_signed:
                continue
            keys_in_post.setdefault(key, name)
        for key, name in keys_in_post.items():  # once per post, however it's spelt
            spellings[key][name] += 1
    folded = fold_prefix_keys(spellings)
    for key in [k for k in spellings if folded[k] != k]:
        spellings[folded[key]].update(spellings.pop(key))
    shown = {}
    for key, root in place_aliases(address, same_stall).items():
        if key in spellings and root in spellings:
            shown[root] = _display(spellings[root])  # the first name, not whichever is commonest
            spellings[root].update(spellings.pop(key))
    _join_chinese_spellings(spellings)
    stalls = [{"name": shown.get(key) or _display(sp), "count": sum(sp.values())}
              for key, sp in spellings.items()]
    stalls.sort(key=lambda s: (-s["count"], s["name"].casefold()))
    return [s for i, s in enumerate(stalls) if i == 0 or s["count"] >= MIN_EXTRA_COUNT][:MAX_STALLS]


def load_stall_names(path: str = NAMES_FILE) -> Dict[str, List[dict]]:
    """post_key -> every name record found for that post. {} if the step hasn't run."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        names = {r["post_key"]: r["names"] for r in json.load(f)}
    # A post pinned by hand ("post_places") may also say what it names: [] for a post about a
    # place with no stall of its own. Done here so the map, press and prices all agree.
    if path == NAMES_FILE:  # not for a file passed in by a test or a one-off run
        overrides = os.path.join(os.path.dirname(__file__), "location_overrides.json")
        with open(overrides, encoding="utf-8") as f:
            for pin in json.load(f).get("post_places", []):
                if "names" in pin:
                    names[pin["post"]] = [{"name": n, "source": "override"} for n in pin["names"]]
    return names


def load_same_stall() -> List[dict]:
    """Stalls known by two names at one place, from "same_stall" in location_overrides.json.

    Each entry: {"address": a piece of the place's address, "names": [...]}. The
    first name is the one shown, and the one press articles are matched under.
    Scoped to the address on purpose: the same names elsewhere are other stalls.
    """
    path = os.path.join(os.path.dirname(__file__), "location_overrides.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("same_stall", [])


def foreign_sign_images(names: Iterable[Mapping], here: Iterable[str], elsewhere: Iterable[str]) -> set:
    """Image ids in one post whose signboard names a stall that trades elsewhere.

    A post comparing two stalls ("lunch at Ah Ong vs Come Daily") is pinned to one
    address, so the other stall's photo would sit in this place's gallery. `here`
    is the stall keys shown at this place and `elsewhere` those shown at other
    places. A photo goes only when its sign is a confident read of a stall that is
    established elsewhere and is not this place's stall under another spelling
    (a key that starts the other's is the same name, shorter or longer), and only
    when the same post also names one of this place's stalls: that is a post
    comparing two stalls. A post that names only the other stall is about that
    stall, so its photos are its subject and stay (the post itself is what sits
    at the wrong place, and dropping photos would not fix that).
    """
    here = {k for k in here if k}
    elsewhere = set(elsewhere)
    names = list(names)
    if not any(stall_key(n["name"]) in here for n in names):
        return set()
    gone = set()
    for n in names:
        key = stall_key(n["name"]) if n.get("source") == SOURCE_SIGN and n.get("image_id") else None
        if (key and n.get("confidence") == "high" and key in elsewhere and key not in here
                and not any(key.startswith(h) or h.startswith(key) for h in here)):
            gone.add(n["image_id"])
    return gone


def place_aliases(address: str, same_stall: Optional[Iterable[Mapping]] = None) -> Dict[str, str]:
    """stall_key -> the key to show it under, for the stalls named twice at this place."""
    out = {}
    for entry in (load_same_stall() if same_stall is None else same_stall):
        if entry["address"].casefold() not in (address or "").casefold():
            continue
        keys = [stall_key(n) for n in entry["names"]]
        out.update({k: keys[0] for k in keys[1:] if k and keys[0]})
    return out


def load_chains() -> List[str]:
    """Stalls with several outlets, from "chains" in location_overrides.json."""
    path = os.path.join(os.path.dirname(__file__), "location_overrides.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("chains", [])


def is_chain(name: str, chains: Iterable[str]) -> bool:
    """True if `name` is (a spelling of) one of the multi-outlet `chains`."""
    key = stall_key(name)
    return key is not None and any(key == stall_key(c) for c in chains)


def sign_names_by_post(path: str = NAMES_FILE, chains: Iterable[str] = ()) -> Dict[str, List[str]]:
    """post_key -> sign-read names to geocode with, for map_posts.py. {} if the
    step hasn't run.

    A chain's name is left out: a sign says "Shiok", not which Shiok, and
    geocoding the bare name pins every such post to one arbitrary outlet. The
    name is still recorded and shown; it just can't choose the place.
    """
    chains = list(chains)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        records = json.load(f)
    out = {}
    for r in records:
        signs = [n["name"] for n in r["names"]
                 if n.get("source") == SOURCE_SIGN and not is_chain(n["name"], chains)]
        if signs:
            out[r["post_key"]] = signs
    return out


# ---------------------------------------------------------------------------
# Running it
# ---------------------------------------------------------------------------
def load_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, value) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def make_client():
    import anthropic

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        path = os.path.join(os.path.dirname(__file__), "..", "secrets", "secrets.py")
        if os.path.exists(path):
            import importlib.util
            spec = importlib.util.spec_from_file_location("secrets", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            key = (getattr(mod, "anthropic", None) or {}).get("api_key")
    if not key:
        print("Error: no Anthropic API key. Set ANTHROPIC_API_KEY or add\n"
              '  anthropic = {"api_key": "..."}  to secrets/secrets.py')
        sys.exit(1)
    return anthropic.Anthropic(api_key=key)


def run(posts, labels, reads, read, limit=None, save=None, log=print, workers=1):
    """Read the storefront images of posts that need it; fill `reads` in place.

    `read(image_path) -> dict` reads one image (see read_sign, read_sign_cli).
    Images already in `reads` are skipped, so an interrupted run resumes.
    Returns the number of images attempted this call.
    """
    by_post = storefront_images(labels)
    todo = [
        img
        for post in posts_needing_sign_read(posts, by_post)
        for img in by_post[post.post_id]
        if img["image_id"] not in reads
    ]
    if limit is not None:
        todo = todo[:limit]

    def attempt(img):
        if not os.path.exists(img["local_path"]):
            return img, None, "image file missing"
        try:
            return img, read(img["local_path"]), None
        except Exception as e:  # one bad image or a rate limit must not lose the run
            return img, None, f"{type(e).__name__}: {e}"

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for n, (img, result, error) in enumerate(pool.map(attempt, todo), 1):
            if error:
                log(f"  ✗ [{n}/{len(todo)}] {img['image_id']}: {error}")
                continue
            reads[img["image_id"]] = result
            mark = "✓" if usable(result) else "·"
            log(f"  {mark} [{n}/{len(todo)}] {img['image_id']}: "
                f"{result['name']} ({result['confidence']})")
            if save and n % 10 == 0:
                save(reads)
    if save:
        save(reads)
    return len(todo)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--posts", default=POSTS_FILE)
    ap.add_argument("--labels", default=LABELS_FILE)
    ap.add_argument("--reads", default=READS_FILE)
    ap.add_argument("--output", default=NAMES_FILE)
    ap.add_argument("--backend", choices=["cli", "api"], default="cli",
                    help="cli: the claude CLI (no API key); api: Anthropic API")
    ap.add_argument("--model", help=f"default: {CLI_MODEL} (cli) or {DEFAULT_MODEL} (api)")
    ap.add_argument("--workers", type=int, default=4, help="parallel reads")
    ap.add_argument("--limit", type=int, help="read at most this many new images")
    ap.add_argument("--dry-run", action="store_true",
                    help="count what would be read; make no API calls")
    args = ap.parse_args()

    posts = load_posts(args.posts)
    labels = load_json(args.labels, None)
    if labels is None:
        print(f"Error: {args.labels} not found. Run classify first.")
        sys.exit(1)
    reads = load_json(args.reads, {})
    by_post = storefront_images(labels)
    needing = posts_needing_sign_read(posts, by_post)
    pending = sum(1 for p in needing for i in by_post[p.post_id] if i["image_id"] not in reads)
    print(f"{len(posts)} posts; {len(needing)} have a storefront photo and no text name; "
          f"{pending} images still to read ({len(reads)} cached)")

    if not args.dry_run and pending:
        if args.backend == "cli":
            claude_bin = find_claude_bin()
            if not claude_bin:
                print("Error: claude CLI not found. Set CLAUDE_BIN to its path.")
                sys.exit(1)
            read = partial(read_sign_cli, model=args.model or CLI_MODEL,
                           claude_bin=claude_bin, workdir=tempfile.mkdtemp())
        else:
            read = partial(read_sign, make_client(), model=args.model or DEFAULT_MODEL)
        run(posts, labels, reads, read, args.limit, workers=args.workers,
            save=lambda r: save_json(args.reads, r))

    records = build_records(posts, by_post, reads)
    save_json(args.output, records)
    signs = sum(1 for r in records if any(n.get("source") == SOURCE_SIGN for n in r["names"]))
    print(f"Wrote {len(records)} posts with a name ({signs} from signs) → {args.output}")


if __name__ == "__main__":
    main()
