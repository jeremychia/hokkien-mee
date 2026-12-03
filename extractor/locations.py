"""Location extraction: turn a post into a list of place-name candidates.

Pure text processing — no network access. Combines Facebook check-ins,
postal codes, addresses, hawker-centre names and curated aliases/overrides.
Geocoding the candidates lives in geocoding.py.
"""

import json
import os
import re
from typing import List, NamedTuple



def load_location_overrides():
    """Load manual location overrides from JSON file."""
    override_file = os.path.join(os.path.dirname(__file__), "location_overrides.json")
    try:
        with open(override_file, 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        # Create default override file if it doesn't exist
        default_overrides = {
            "merges": {},
            "renames": {},
            "excludes": []
        }
        with open(override_file, 'w', encoding='utf-8') as f:
            json.dump(default_overrides, f, indent=2)
        print(f"Created default location override file: {override_file}")
        return default_overrides
    except json.JSONDecodeError as e:
        print(f"Error parsing location overrides: {e}")
        return {"merges": {}, "renames": {}, "excludes": []}


def apply_location_overrides(location, overrides):
    """Apply manual location overrides."""
    if not location:
        return location
    
    # Skip excluded locations
    if location in overrides.get('excludes', []):
        return None
    
    # Apply renames first
    if location in overrides.get('renames', {}):
        location = overrides['renames'][location]
    
    # Apply merges (redirect to canonical location)
    if location in overrides.get('merges', {}):
        location = overrides['merges'][location]
    
    return location


# Load manual overrides and merge with existing aliases
_OVERRIDES = load_location_overrides()


# Known location aliases — map colloquial/variant names to canonical geocodable names
LOCATION_ALIASES = {
    # Manual merges from override file (highest priority)
    **_OVERRIDES.get('merges', {}),
    # Hawker centres / markets — colloquial → canonical
    "tiong bahru food market": "Tiong Bahru Market",
    "old airport market": "Old Airport Road Food Centre",
    "old airport road market": "Old Airport Road Food Centre",
    "berseh hawker centre": "Berseh Food Centre",
    "berseh hawker center": "Berseh Food Centre",
    "smith street market & hawker center": "Chinatown Complex",
    "smith street market and hawker center": "Chinatown Complex",
    "smith street market": "Chinatown Complex",
    "mayflower hawker centre": "Mayflower food Center",
    "mayflower hawker center": "Mayflower food Center",
    "mayflower food center": "Mayflower food Center",
    "mayflower food centre": "Mayflower food Center",
    "mayflower hawker ctr": "Mayflower food Center",
    # Area names → specific food venues (area names alone are too vague to geocode correctly)
    "golden mile": "golden mile food centre",
    "tiong bahru": "tiong bahru market",
    "chinatown": "050335",  # Chinatown Complex postal code
    "holland village": "44 holland drive",  # Holland Drive Market & Food Centre
    "beauty world": "588177",  # Beauty World Centre postal code (digit query bypasses whitelist)
    "beauty world centre": "588177",
    "newton": "newton food center",
    "tanjong pagar": "081006",  # Tanjong Pagar Plaza postal code
    # Known stall → address mappings (stalls not indexed on geocoders)
    "kim keat hokkien mee": "511 Bishan Street 13",
    "kim keat hokkien mee - official": "511 Bishan Street 13",
    "ahjie hokkien mee": "7 Lorong 8 Toa Payoh",
    "ah ong hokkien mee": "68 Geylang Bahru",
    "chuan fried hokkien prawn mee": "80 Circuit Road",  # unit # breaks OneMap
    "chuan fried hokkien prawn mee 川炒福建虾面": "80 Circuit Road",
    "hokkien mee club": "500 Clemenceau Avenue North",  # Newton Food Centre #01-70, Shiok's sister brand
    "shiok hokkien mee": "588177",  # Beauty World Centre (digit query bypasses whitelist)
    "ho ji fried hokkien prawn noodles": "Mayflower food Center",
    "big fat boy fried hokkien mee": "352 Clementi Avenue 2",
    "bedok 69 hokkien mee": "69 Bedok South Avenue 3",
    "uncle peter hokkien mee": "216 Bedok North Street 1",
    "ah huat hokkien prawn mee": "216 Bedok North Street 1",
    "old airport hawker ctr": "Old Airport Road Food Centre",
    "old airport hawker centre": "Old Airport Road Food Centre",
    "old airport hawker center": "Old Airport Road Food Centre",
    "ah hak fish soup": "69 Bedok South Avenue 3",
    "sheng cheng char kway teow": "665 Buffalo Road",
    "yong heng hokkien mee": "155 Bukit Batok Street 11",
    "hokkien man hokkien mee": "18 lorong 7 toa payoh",
    # Stalls added from backfill geocoding failures
    "tian tian lai fried hokkien mee": "127 Lorong 1 Toa Payoh",
    "hong heng fried sotong prawn mee": "Tiong Bahru Market",
    "hong heng hkm tiong bahru market": "Tiong Bahru Market",
    "tian seng fried hokkien mee": "79A Circuit Road",
    "chuan hokkien mee": "80 Circuit Road",
    "hup seng hokkien mee": "505 Jurong West Street 52",
    "com hokkien mee": "44 Owen Road",
    "enjoy eating house and bar": "462 Crawford Lane",
    "enjoy eating house": "462 Crawford Lane",
    # Venue aliases (& character, parentheses break geocoders)
    "tampines st 82 blk 844 kopitiam": "844 Tampines Street 82",
    "clementi mall food court": "3155 Commonwealth Avenue West",
    "clementi ave 2 food centre & market": "clementi avenue 2 food centre",
    "bukit timah market & food centre": "bukit timah food centre",
    "north bridge rd hawker centre": "north bridge road food centre",
    "hainanese village centre (lorong ah soo market)": "105 hougang avenue 1",
    "hainanese village centre": "105 hougang avenue 1",
    "fortune centre 金隆大廈, 190 middle road": "190 middle road",
    "bedok interchange food center": "bedok interchange hawker centre",
    "redhill hawker center": "redhill food centre",
    "tao payoh lorong 6 block 51": "310051",
    "bedok south avenue 3 block 69": "69 bedok south avenue 3",
    "mayflower market and hawker centre": "Mayflower food Center",
    "mayflower market & hawker centre": "Mayflower food Center",
    "mayflower market and food centre": "Mayflower food Center",
    "mayflower market & food centre": "Mayflower food Center",
}

# Common Singapore abbreviations used in posts
SG_ABBREVIATIONS = {
    "amk": "Ang Mo Kio",
    "tpy": "Toa Payoh",
    "cck": "Choa Chu Kang",
    "jw": "Jurong West",
    "je": "Jurong East",
    "bb": "Bukit Batok",
    "bt": "Bukit",
    "bm": "Bukit Merah",
    "bp": "Bukit Panjang",
}


# Known-name matching: find names we already have curated entries for.
_MIN_KNOWN_NAME_LEN = 6


def make_name_finder(names):
    """Build a function that finds known place names inside free text.

    Matching is case-insensitive and whole-word, but the function returns
    each name in its *canonical* spelling (as given in `names`), because
    apply_location_overrides looks names up case-sensitively. Names shorter
    than _MIN_KNOWN_NAME_LEN or made only of digits are skipped: too many
    false positives.
    """
    by_fold = {}
    for name in names:
        if len(name) >= _MIN_KNOWN_NAME_LEN and not re.fullmatch(r"[\d\s]+", name):
            by_fold.setdefault(name.casefold(), name)
    if not by_fold:
        return lambda text: []
    # longest first so "chinatown complex" wins over "chinatown"
    alternation = "|".join(re.escape(k) for k in sorted(by_fold, key=len, reverse=True))
    pattern = re.compile(rf"(?<!\w)(?:{alternation})(?!\w)", re.I)

    def find(text):
        found = []
        for m in pattern.finditer(text):
            canonical = by_fold[m.group(0).casefold()]
            if canonical not in found:
                found.append(canonical)
        return found

    return find


# An explicit exclude beats an inferred match, in any letter case: the
# exclude list is exact-case, so without this 'Chinatown' (excluded as too
# vague) would sneak back in via the lowercase 'chinatown' alias.
_EXCLUDED_FOLDED = {e.casefold() for e in _OVERRIDES.get("excludes", [])}
_find_known_names = make_name_finder(
    n for n in LOCATION_ALIASES if n.casefold() not in _EXCLUDED_FOLDED
)



# ---------------------------------------------------------------------------
# Query cleaning
# ---------------------------------------------------------------------------
def clean_query(query):
    """Generate cleaned variations of a query for better geocoding."""
    variations = []
    q = query.strip()

    # Check alias first (exact match on raw input)
    alias = LOCATION_ALIASES.get(q.lower())
    if alias:
        variations.append(alias)

    # Also check alias on ASCII-stripped version (for "Chuan Fried Hokkien Prawn Mee 川炒…")
    q_ascii = re.sub(r'[^\x00-\x7F]+', ' ', q).strip()
    q_ascii = re.sub(r'[.\-]+$', '', q_ascii).strip()  # strip trailing dots/dashes
    q_ascii = re.sub(r'\s+', ' ', q_ascii).strip()
    if q_ascii and q_ascii.lower() != q.lower():
        alias_ascii = LOCATION_ALIASES.get(q_ascii.lower())
        if alias_ascii and alias_ascii not in variations:
            variations.append(alias_ascii)

    # Iteratively strip leading junk words (handles chained artifacts like
    # "ny times I reached Old Airport market" → "Old Airport market")
    _JUNK = (
        r'the|a|an|my|this|that|one|of|ny|at|in|I|to|very|towards|from|'
        r'no one|only|just|every|many|some|few|have|had|has|went|'
        r'go|going|was|been|am|is|are|tried|known|times|reached|'
        r'like|love|stall|place|spot'
    )
    prev = None
    while prev != q:
        prev = q
        q = re.sub(rf'^(?:{_JUNK})\s+', '', q, flags=re.I).strip()

    # Filter false positives — generic phrases that aren't locations
    if not q or len(q) < 4:
        return variations
    if re.search(r'\b(?:goal|say in|stay in|known place|have a say|better$|worse$|not very clean$)\b', q, re.I):
        return variations
    # Reject standalone generic terms
    if q.lower() in {
        'coffeeshop', 'coffee shop', 'market', 'food court', 'foodcourt',
        'food centre', 'food center', 'hawker', 'hawker centre',
        'hawker center', 'market and hawker centre', 'new hawker centre',
        'stall', 'kopitiam', 'eating house', 'food house',
    }:
        return variations

    variations.append(q)

    # Check alias after cleaning too
    alias2 = LOCATION_ALIASES.get(q.lower())
    if alias2 and alias2 not in variations:
        variations.append(alias2)

    # Strip Chinese characters
    ascii_only = re.sub(r'[^\x00-\x7F]+', ' ', q).strip()
    ascii_only = re.sub(r'\s+', ' ', ascii_only).strip().rstrip('.')
    if ascii_only and ascii_only != q and len(ascii_only) > 3:
        variations.append(ascii_only)

    # Strip trailing " - Official" or similar
    no_suffix = re.sub(r'\s*[-–]\s*Official\s*$', '', q, flags=re.I).strip()
    if no_suffix != q and no_suffix:
        variations.append(no_suffix)

    # S-11 prefix removal
    s11_match = re.match(r'S-?11\s+(.+)', q, re.I)
    if s11_match:
        variations.append(s11_match.group(1))

    # Split on " at " — try the location part after the preposition
    if ' at ' in q.lower():
        idx = q.lower().index(' at ')
        after = q[idx + 4:].strip()
        if after and len(after) > 5:
            variations.append(after)
            a_alias = LOCATION_ALIASES.get(after.lower())
            if a_alias:
                variations.append(a_alias)
            # Expand abbreviations in the 'after' part too
            after_words = after.split()
            exp_after = []
            changed_a = False
            for w in after_words:
                exp = SG_ABBREVIATIONS.get(w.lower())
                if exp:
                    exp_after.append(exp)
                    changed_a = True
                else:
                    exp_after.append(w)
            if changed_a:
                variations.append(' '.join(exp_after))

    # Strip "Coffee Shop"/"Coffeeshop" suffix (confuses address geocoding)
    no_cs = re.sub(r'\s*(?:coffee\s*shop|coffeeshop)\s*$', '', q, flags=re.I).strip()
    if no_cs != q and no_cs and len(no_cs) > 5:
        variations.append(no_cs)

    # Strip trailing stall numbers ("80 Circuit Road 27" → "80 Circuit Road")
    no_stall = re.sub(r'\s+#?\d{1,2}\s*$', '', q).strip()
    if no_stall != q and no_stall and len(no_stall) > 5:
        variations.append(no_stall)

    # Try without "Blk"/"Block" prefix
    no_blk = re.sub(r'^(?:Blk|Block)\s+', '', q, flags=re.I).strip()
    if no_blk != q and no_blk:
        variations.append(no_blk)

    # Expand common Singapore abbreviations (AMK → Ang Mo Kio, etc.)
    words = q.split()
    expanded_words = []
    changed = False
    for w in words:
        exp = SG_ABBREVIATIONS.get(w.lower())
        if exp:
            expanded_words.append(exp)
            changed = True
        else:
            expanded_words.append(w)
    if changed:
        variations.append(' '.join(expanded_words))

    # Add "Singapore" suffix if not present
    if 'singapore' not in q.lower():
        variations.append(q + ' Singapore')

    # Deduplicate while preserving order
    seen = set()
    unique = []
    for v in variations:
        key = v.lower()
        if key not in seen:
            seen.add(key)
            unique.append(v)

    return unique


# "HKM" is how the group abbreviates Hokkien Mee: "Big Fat Boy HKM".
# Same-line whitespace only: the scraper leaks the logged-in user's name onto
# its own line above the text, and \s would glue it onto the stall name.
_HKM_RE = re.compile(r"((?:[A-Z][\w'-]*[ \t]+){1,4})(?:HKM|Hkm)\b")
# Words that can never begin a stall name, stripped from the front of a
# candidate. Two groups:
#  * closed-class English words (pronouns, prepositions, conjunctions,
#    auxiliary verbs, adverbs, greetings): a fixed, small set, so listing all
#    of them is a rule rather than a patch for the words seen so far. Check a
#    word against the stall names before adding it: "You" is a pronoun but
#    "You Fu" is a real stall, so "you" is deliberately absent;
#  * open-class words that describe the noodles rather than name a stall.
_HKM_FILLER = {
    # determiners / pronouns
    "the", "this", "that", "these", "those", "a", "an", "my", "his", "her",
    "our", "their", "your", "its", "it's", "it", "i", "we", "he", "she",
    "they", "me", "us", "another", "any", "some", "one", "every", "all", "both",
    "more", "most", "other", "such",
    # prepositions / conjunctions
    "in", "on", "at", "to", "for", "of", "from", "with", "by", "about", "after",
    "before", "near", "and", "or", "but", "so", "if", "when", "while", "because",
    # auxiliary verbs
    "is", "are", "was", "were", "be", "been", "am", "do", "does", "did", "have",
    "has", "had", "can", "cannot", "could", "will", "would", "should", "may",
    "might", "must", "make",
    # adverbs / greetings
    "definitely", "really", "very", "also", "just", "still", "even", "only",
    "always", "never", "maybe", "probably", "actually", "hello", "hi", "hey",
    "fellow",
    # verbs that precede a dish: "Having HKM", "Ordered HKM"
    "having", "ordered", "need", "tried", "trying", "try", "eating", "ate",
    "went", "going", "love", "loved", "want", "wanted",
    # adjectives / descriptions
    "best", "good", "great", "nice", "delicious", "yummy", "huge", "born",
    "first", "last", "singapore", "spanish", "wet", "dry", "fried",
    "complimentary", "spicy", "crispy",
}
# Not a stall if nothing but these remains after the filler is stripped.
_HKM_GENERIC = {
    "worst", "tallest", "top", "standard", "street", "food", "court", "centre",
    "center", "hawker", "chinese", "breakfast", "consistent", "michelin",
    "presentation", "new", "damn", "high", "sg", "ai", "xd",
}


def hkm_stall_names(text):
    """Stall names written as '<Name> HKM', as '<Name> Hokkien Mee'.

    Leading filler ("This", "Best", "Definitely") is dropped. If nothing is
    left, or only generic description remains ("Food Court", "Standard"), it
    was a sentence fragment, not a stall.
    """
    names = []
    for m in _HKM_RE.finditer(text):
        words = m.group(1).split()
        while words and words[0].casefold() in _HKM_FILLER:
            words.pop(0)
        if not words:
            continue
        if all(w.casefold() in _HKM_GENERIC for w in words):
            continue
        if sum(ch.isalpha() for ch in "".join(words)) < 2:
            continue  # a lone letter ("U") is not a name
        name = " ".join(words) + " Hokkien Mee"
        if 5 < len(name) < 60 and name not in names:
            names.append(name)
    return names



# ---------------------------------------------------------------------------
# Location extraction from post text
# ---------------------------------------------------------------------------
_POSTAL_RE = re.compile(r'(?<![\d.+-])(?:singapore\s*)?(?<!\d)(\d{6})(?!\d)', re.I)
_FOREIGN_RE = re.compile(
    r'^[\s,.]*(?:vietnam|viet nam|malaysia|thailand|indonesia|china|hong kong|taiwan|'
    r'japan|korea|philippines|cambodia|myanmar|india|australia)', re.I)


def _extract_from_text(text, candidates):
    """Extract location candidates from a block of text (post or comment)."""
    # 1. Singapore postal codes: exactly six digits, not part of a longer
    #    number ("Bkk Delivery: 0639295615", "call 88116989") and not an
    #    address in another country ("Ho Chi Minh 700000, Vietnam").
    text_no_urls = re.sub(r'https?://\S+', '', text)
    for m in _POSTAL_RE.finditer(text_no_urls):
        pc = m.group(1)
        if pc[0] in '012345678' and not pc.startswith('000') \
                and not _FOREIGN_RE.search(text_no_urls[m.end(): m.end() + 40]):
            candidates.append(pc)

    # 2. Block + street address patterns
    _ROAD_SUFFIX = (
        r'(?:street|st|ave|avenue|road|rd|drive|dr|cres|crescent|walk|way|'
        r'lane|lor|lorong|close|terrace|link|central|north|south|east|west)'
    )
    _AREA_NAMES = (
        r'(?:ang mo kio|tampines|bedok|toa payoh|geylang|hougang|jurong|'
        r'bukit|serangoon|yishun|woodlands|clementi|pasir|circuit|owen|'
        r'adam|beach|smith|marine|kelantan|jalan|anchorvale|sengkang|'
        r'punggol|bishan|commonwealth|queenstown|bendemeer|kallang|'
        r'whampoa|balestier|novena|telok|changi|simei|kembangan|'
        r'aljunied|mountbatten|macpherson|paya|upper|lower)'
    )
    block_patterns = [
        # "Blk 308C Punggol Walk" or "Block 304, Woodlands Street 31"
        rf'(?:blk|block)\s*(\d+[A-Za-z]?[\s,]+[A-Za-z\s]+{_ROAD_SUFFIX}(?:\s+\d+)?)',
        # "290 Jalan Besar", "31 Jalan Kukoh" — "Jalan X" where X isn't a road suffix
        r'(\d+[A-Za-z]?\s+[Jj]alan\s+[A-Za-z]+(?:\s+[A-Za-z]+)?)',
        # "828 Tampines Ave 3" — number-first with known area name
        rf'(\d+[A-Za-z]?\s+{_AREA_NAMES}\s*{_ROAD_SUFFIX}?(?:\s+\d+)?)',
        # Standalone street address: "31 Kelantan Lane", "68 Geylang Bahru"
        rf'(\d+[A-Za-z]?\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+{_ROAD_SUFFIX})',
    ]
    for pat in block_patterns:
        for m in re.findall(pat, text, re.I):
            addr = re.sub(r'\s+', ' ', m).strip()
            addr = re.split(r'[.!?\n]', addr)[0].strip().rstrip(',')
            if len(addr) > 5:
                candidates.append(addr)

    # 3. Named hawker centres / food courts / markets / coffeeshops
    hawker_patterns = [
        r'([A-Z][\w\s\'\-]{2,30}(?:hawker\s*cent(?:re|er)|food\s*cent(?:re|er)|food\s*court|food\s*house|eating\s*house|market(?:\s*(?:&|and)\s*(?:food\s*cent(?:re|er)|hawker(?:\s*cent(?:re|er))?))?|coffee\s*shop|coffeeshop|kopitiam))',
        r'((?:hawker\s*cent(?:re|er)|food\s*cent(?:re|er)|food\s*court)\s+[A-Z][\w\s\'\-]+)',
        # "hawker Ctr" abbreviation
        r'([A-Z][\w\s\'\-]{2,30}(?:hawker\s*ctr))',
    ]
    for pat in hawker_patterns:
        matches = re.findall(pat, text, re.I)
        for m in matches:
            name = re.sub(r'\s+', ' ', m).strip()
            name = re.sub(r'^(?:at|in|the|a|an|of|or|my|this|from)\s+', '', name, flags=re.I).strip()
            if len(name) > 5 and len(name) < 80:
                candidates.append(name)

    # 4. Known area / neighbourhood names — "Beauty World", "Bukit Batok", etc.
    area_pattern = re.findall(
        r'\b(Beauty\s+World|Holland\s+Village|Tiong\s+Bahru|'
        r'Golden\s+Mile|Tanjong\s+Pagar|Telok\s+Ayer|'
        r'Chinatown|Geylang\s+Serai|Little\s+India|'
        r'Bugis|Lavender|Bencoolen|Novena|Newton)\b',
        text, re.I
    )
    for area in area_pattern:
        candidates.append(area.strip())

    # 5. Named stalls — proper-noun-like names before "Hokkien Mee" etc.
    stall_patterns = re.findall(
        r'((?:[A-Z][\w\'-]*\s+){1,4}(?:Fried\s+)?(?:Hokkien|Prawn)[\w\s\']*(?:Mee|Noodle|Mie)s?)',
        text,
    )
    for m in stall_patterns:
        name = re.sub(r'\s+', ' ', m).strip()
        generic = {
            'hokkien mee', 'fried hokkien mee', 'hkm', 'hokkien mie',
            'the hokkien mee', 'a hokkien mee', 'my hokkien mee',
            'this hokkien mee', 'good hokkien mee', 'nice hokkien mee',
            'best hokkien mee', 'great hokkien mee', 'their hokkien mee',
            'your hokkien mee', 'our hokkien mee', 'any hokkien mee',
            'some hokkien mee', 'one hokkien mee', 'every hokkien mee',
        }
        if name.lower() in generic:
            continue
        if len(name) > 5 and len(name) < 60:
            candidates.append(name)

    # 6. "Address:" prefix — explicit address mention
    addr_match = re.search(
        r'[Aa]ddress\s*:?\s*(.+?)(?:\n|$)', text
    )
    if addr_match:
        addr_text = addr_match.group(1).strip().rstrip('.')
        if len(addr_text) > 5 and len(addr_text) < 100:
            candidates.append(addr_text)


def _name_guesses(text):
    """Names *inferred* from free text: curated-alias matches and "<Name> HKM".

    These are guesses (a chain such as Shiok has many outlets), so callers
    must try them after explicit data such as the Facebook check-in.
    """
    return _find_known_names(text) + hkm_stall_names(text)


def _is_address_shaped(candidate):
    """True for a block/street address or postal code ("844 Tampines St 82",
    "560721"): a candidate that starts with a digit.

    Rule C. Of 71 real posts pinned only because of a comment (read and
    labelled by hand), address-shaped candidates were right ~55% of the time
    and names/phrases ~22% ("Wow at a food court nearby" pinned a Tampines
    post to Toa Payoh). A commenter naming a stall is usually recommending or
    comparing it, not saying where the post's own stall is; naming an address
    usually answers "where is this?". Replayed on the real data, the rule
    keeps 20 of the 28 good comment-only pins and drops 20 of the 35 wrong
    ones. Imperfect: "Try the one at Blk 892A..." is also address-shaped and
    is a recommendation.
    """
    return candidate.lstrip()[:1].isdigit()


class CandidateTiers(NamedTuple):
    """Candidates split by how much they can be trusted.

    explicit: stated by the author or matched from text shape (postal code,
              address, hawker centre, check-in, stall-name pattern).
    inferred: guessed from a known name or an abbreviation ("X HKM"). A chain
              like Shiok has many outlets, so a guess must never outrank
              explicit data.
    """

    explicit: List[str]
    inferred: List[str]


EXPLICIT = "explicit"
INFERRED = "inferred"

# Where in the post a candidate came from.
SOURCE_TEXT = "text"  # matched from the post's own text
SOURCE_CHECKIN = "checkin"  # the Facebook check-in location field
SOURCE_COMMENT = "comment"  # an address-shaped clue in a comment
SOURCE_GUESS = "guess"  # inferred from the post text (known name / "X HKM")
SOURCE_SIGN = "sign"  # a stall name read off a photo's signage (stall_names.py)


class Candidate(NamedTuple):
    """One location candidate and where it came from."""

    text: str
    tier: str  # EXPLICIT or INFERRED
    source: str  # SOURCE_*


def stall_name_guesses(text):
    """Public name for the text-only guesses; stall_names.py records them."""
    return _name_guesses(text)


def extract_candidates(post, sign_names=()):
    """Extract place-name candidates from a `Post`, each with its provenance.

    `sign_names` are stall names read off the post's photos (see
    stall_names.py). They are *inferred*, tried before the text guesses: a
    sign names a stall but not which outlet, and within a tier OneMap is tried
    for every candidate before Nominatim, so as explicit candidates they
    displaced check-ins that only Nominatim resolves (a "Shiok" sign beat a
    Kovan check-in and pinned the post to Beauty World).

    Returns `Candidate`s in the order they should be tried: explicit first,
    then inferred. Within the explicit tier, most to least specific:
      1. Singapore 6-digit postal code
      2. Block/Blk + street address
      3. Hawker centre / food court name
      4. Named area / neighbourhood
      5. Stall name from text
      6. Facebook check-in location field
      7. Address-shaped clues from comments (lower priority; names never count)

    Comments are held to a stricter standard than the post: they may add only
    address-shaped candidates (see `_is_address_shaped`), never a bare name.
    """
    text = post.text
    location = post.checkin

    # Apply location overrides to Facebook check-in location field
    if location:
        processed_location = apply_location_overrides(location, _OVERRIDES)
        if processed_location:  # None means excluded
            location = processed_location

    # Extract from post text (highest priority)
    from_text = []
    _extract_from_text(text, from_text)

    # Facebook check-in location field
    from_checkin = [location] if location else []

    # Extract from comments (lower priority — after the post's own candidates).
    # Kept apart from the post's so the stricter comment rule can be applied.
    comment_texts = [c.text for c in post.comments]  # already cleaned by parse_post
    from_comments = []
    for comment_text in comment_texts:
        if comment_text:
            _extract_from_text(comment_text, from_comments)

    # Guessed names come from the post only. A comment naming a stall or area
    # (even one we can expand to a curated address) is usually recommending or
    # comparing it, so comments contribute no inferred candidates at all.
    guesses = _name_guesses(text)

    # Deduplicate across both tiers, keeping each name in the highest tier
    # (and the first source) it appears in, and apply the manual overrides.
    seen = set()

    def clean(raw, tier, source):
        unique = []
        for c in raw:
            processed = apply_location_overrides(c, _OVERRIDES)
            if not processed:  # None means excluded
                continue
            # Checked on the final candidate (after overrides) and before it
            # claims a slot in `seen`, so a rejected comment name cannot block
            # the same name from a later tier of the post itself.
            if source == SOURCE_COMMENT and not _is_address_shaped(processed):
                continue
            key = processed.lower().strip()
            if key not in seen:
                seen.add(key)
                unique.append(Candidate(processed, tier, source))
        return unique

    return (
        clean(from_text, EXPLICIT, SOURCE_TEXT)
        + clean(from_checkin, EXPLICIT, SOURCE_CHECKIN)
        + clean(from_comments, EXPLICIT, SOURCE_COMMENT)
        + clean(list(sign_names), INFERRED, SOURCE_SIGN)
        + clean(guesses, INFERRED, SOURCE_GUESS)
    )


def split_tiers(candidates):
    """The strings of `Candidate`s, grouped into (explicit, inferred) tiers."""
    return CandidateTiers(
        [c.text for c in candidates if c.tier == EXPLICIT],
        [c.text for c in candidates if c.tier == INFERRED],
    )


def extract_candidate_tiers(post, sign_names=()):
    """The candidate strings of `extract_candidates`, split into trust tiers."""
    return split_tiers(extract_candidates(post, sign_names))


def extract_location_candidates(post):
    """All candidates, explicit first and then inferred, as one flat list."""
    return [c.text for c in extract_candidates(post)]
