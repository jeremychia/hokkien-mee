# Naming and recognition patterns

What we learnt about finding stall names, matching them to places and matching them to press articles. Each rule exists because a real case went wrong. Where a rule lives in code is given in brackets; every rule has a test.

Contents: [1. Where a stall name comes from](#1-where-a-stall-name-comes-from) · [2. Which names to drop](#2-which-names-to-drop) · [3. Matching names to press articles](#3-matching-names-to-press-articles) · [4. Pins, places and merging](#4-pins-places-and-merging) · [5. Cleaning article text](#5-cleaning-article-text) · [6. Where to fix what](#6-where-to-fix-what)

---

## 1. Where a stall name comes from

A post gets names from three sources, strongest last.

| Source | How | Weakness |
|---|---|---|
| Text pattern | `<Name> HKM` (`_HKM_RE` in `locations.py`): one to four capitalised words before "HKM" | Finds comparisons too: "can fight with **Chuan HKM**" is not the stall in the photo |
| Known name | A curated alias found in the text (`LOCATION_ALIASES`) | A wrong alias pins every post, see §4 |
| Signboard | The photo is read by a model (`stall_names.py`) | Only run for posts that need it |

**The text pattern only knows `<Name> HKM`.** "The Hokkien Mee Club" has its distinctive word *after* "Hokkien Mee", so no text pattern finds it. Fix: add it as a known name (`"hokkien mee club"` in `LOCATION_ALIASES`).

**A text name counts only if it is a stall.** A post's signboard is read only when the text names no stall. These do not count as stall names, so the post still gets its sign read (`posts_needing_sign_read`):

- `Block 90 Whampoa Drive`, `Blk 68 Geylang Bahru`, `828 Tampines Ave 3` (addresses)
- `Stall from old airport hawker ctr`, `clementi mall food court` (place descriptions)
- `Singapore Fried Hokkien Mee` is *not* in this list; see "real names" below

**Ask the sign reader for both scripts.** Asked for the name "exactly as written", the model picked one script and was inconsistent: a Fire Monkey sign (Chinese 火候福建面 above English FIRE MONKEY) was read as the English in 5 photos and as the Chinese only in a sixth. Of 573 reads, 89 were Chinese-only, and about 45 of those had an English name on the sign. The prompt now asks for `ENGLISH NAME / 中文名` and says a dish line (`Hokkien Mee`, `炒福建虾面`) is not the name. The Chinese-only reads were re-read; 45 gained an English name, 15 stayed Chinese-only (signs with no English, such as 何記 variants), 4 became null (the sign was only a dish line). A bilingual name keys on its English half, so `FIRE MONKEY / 火候福建面` and `Fire Monkey` are one stall. After changing the prompt, clear the reads you want redone from `sign_reads.json`; the step reads only what is missing.

**A logo beside a dish line is one name.** Mdm Zhang's sign has a round logo `Mdm Zhang` beside `FRIED HOKKIEN MEE`; You Fu's has `YOU FU` above `FRIED HOKKIEN PRAWN NOODLE`. The prompt first said a dish line is not the name, so the reads were just `Mdm Zhang` and `YOU FU`. Now a dish line is not a name *on its own*, but a logo or brand on the same sign is reported together with it, as printed: `Mdm Zhang Fried Hokkien Mee`, `YOU FU Fried Hokkien Prawn Noodle / 友富福建面`. Spellings still group (the key drops dish words). Only the 8 photos of these two stalls were re-read; other cached brand-only reads keep their short names until re-read.

**A sign read can name the neighbour.** At 660A Edgedale Plains the photo's menu board said `Five Ten` (a Western Grill stall); the noodle stall's own sign is only a dish line. The reader marked it "inferred from the shared counter" and gave medium confidence. The read was set to null by hand (a note is kept in its `evidence`). Where no name is legible the pin shows only the address. Watch for evidence that says "inferred" or "most likely".

**Trust the signboard over the text.** Text mentions other stalls: "by Shiok", "can fight with Chuan HKM", "read our Shiok Hokkien Mee review". A signboard is the stall in the photo.

## 2. Which names to drop

Rules in `consolidate_stalls` / `is_generic` (`stall_names.py`).

| Name | Why it is dropped | Rule |
|---|---|---|
| `Hokkian Mie`, `SG Hokkien Prawn Mee` | Names a dish, not a stall | Every word is a generic word (`hokkien mee prawn fried noodle sg singapore stall the and`) |
| `Golden Mile` at Golden Mile Food Centre | Repeats the venue | Name words all appear in the address |
| `Newton` at Newton Food Centre | Same | Same |
| `Tampines St 82 Blk 844 Kopitiam` | An address | Starts with a digit, has a 6-digit postal code, or has a place word (`centre court kopitiam blk hawker`) |
| A second stall seen in only one post | Probably a mention | A stall after the top one needs **2 posts**; at most 3 stalls shown |

### Real names that look generic

`"real_names"` in `location_overrides.json` lists names that pass the generic test but are a real signboard.

| Sign | Why it is real |
|---|---|
| `SINGAPORE FRIED HOKKIEN MEE`, #32 Whampoa Makan Place | The stall's own name, in 3 photos. It was dropped because "singapore" is a generic word, and "Chuan" (from one comparison post) was shown instead |

Add a name here only after reading the signboard. `SG Hokkien Prawn Mee` stays generic. Note that `SINGAPORE FRIED HOKKIEN MEE & SEAFOOD` is a different sign (keyed on "seafood") and is not affected.

### Chains

`"chains"` lists names with several outlets (`Shiok Hokkien Mee`). Two rules:

1. **A chain name never chooses the place.** A sign says "Shiok", not which Shiok, and geocoding it pinned every post to Beauty World.
2. **A chain named only in post text is dropped where a signboard names another stall.** The Hokkien Mee Club (Newton) is by Shiok's founder, so its posts say "by Shiok" and "sister brand". That counted as 5 Shiok posts against 2 sign reads of the club. Now at a pin where a sign names a non-chain stall, a text-only chain name is ignored. A chain read *off a sign at that pin* is kept.

Examples:

| Posts at one pin | Shown |
|---|---|
| sign "the HOKKIEN MEE CLUB", text "Hokkien Mee Club" + "Shiok Hokkien Mee" | Hokkien Mee Club |
| sign "the HOKKIEN MEE CLUB" ×2, sign "SHIOK HOKKIEN MEE", text "Shiok" | both stalls |
| text "Shiok Hokkien Mee" only, no signs | Shiok Hokkien Mee |

### Same stall, different spelling

`stall_key` strips generic words and joins what is left, so spellings share a key:

- `Chuan Fried Hokkien Prawn Mee` = `Chuan Hokkien Mee` → `chuan`
- `AhJie` = `Ah Jie Hokkien Mee` → `ahjie`
- `the HOKKIEN MEE CLUB` = `Hokkien Mee Club` → `club`
- A bilingual name keys on its Latin half; a Chinese-only name keys on its characters.

Still separate (not yet aliased): `Original Simon Road Hokkien Mee` and `Original Simon Hokkien Mee`.

### Things that are not postal codes or places

Found when a pin titled just "Singapore" (3 unrelated posts) appeared in the middle of the island (`locations.py`, `geocoding.py`):

| Text | Wrongly read as | Rule |
|---|---|---|
| `Bkk Delivery: 0639295615`, `call 88116989` | postal codes `295615`, `116989` | A postal code is exactly six digits, not inside a longer number, not after `+ - .` (`_POSTAL_RE`) |
| `...700000, Vietnam` | Singapore `700000` | A code followed by another country's name is dropped (`_FOREIGN_RE`) |
| `@[61581281427575:...]` (a Facebook id) | five codes | Same six-digit rule |
| Nominatim answering a fake code with the country, `Singapore` | a place at the island's centre | `nominatim_search` rejects an answer with no part before "Singapore"; bad cache entries were cleared |

## 3. Matching names to press articles

`press.py`. A stall name is reduced to its **core** by dropping dish words, then matched in article text.

| Name | Core | Matches |
|---|---|---|
| `Chuan Fried Hokkien Prawn Mee` | `chuan` | "Chuan Fried Hokkien Mee" |
| `Born Hokkien Prawn Mee` | `born` | needs a dish word after it |
| `Swee Guan Hokkien Mee` | `swee guan` | two words match on their own, with hokkien/prawn within 60 characters |
| `泉記熟食` | the characters | two or more Chinese characters match on their own |

### One-word cores are the risk

Most false matches came from one-word cores: street names ("Chuan"), venues, adjectives.

| Rule | Example it accepts | Example it rejects |
|---|---|---|
| A dish word within 25 characters **after** the name (`STRICT_NEAR`) | "The Neighbourwok has popular hokkien mee"; "HERNG Hao Chi Hokkien Mee" | "The Neighbourwok opened a cafe with great coffee" |
| For adjective-like names only (`ADJECTIVE_CORES = {"shiok"}`) the dish words must follow **immediately** (`STRICT_FOLLOW`) | "Shiok Hokkien Mee at Golden Mile" | "Swee Guan Hokkien Mee: Shiok charcoal-fried hokkien mee" (shiok is just "great") |
| A core of 4 or fewer letters is not used | - | `eng`, `you`, `fire` |
| `STOP_CORES` never match | - | `house seafood singapore tiong bahru golden jackson mushroom umami nook monkey ...` |

**A rule that fixes one false match can lose real ones.** The adjacency rule for "shiok" was first applied to every one-word name; it cost HERNG (3 articles) and The Neighbourwok (5). Only apply the strict rule to names that double as words.

**Add to `STOP_CORES` when a core is a common word.** `house` and `seafood` came from `Rainbow Rice House` and `Singapore Fried Hokkien Mee & Seafood`; `singapore` from the stall above.

### Names with two halves

A bilingual name has a Latin and a Chinese half. Use the Latin half; use the Chinese half only when the Latin half is unusable (a stop word) and the Chinese part is 3+ characters.

- Umami: `umami` was in `STOP_CORES`, and the Chinese half was ignored, so its articles were missed. The Chinese half is now used when the Latin half is unusable.
- Too loose: letting any Chinese half match (for example `古早味`, "old-time taste", a phrase on many signs) gave 7 false matches. It is now limited to 3+ characters on a name that also has a Latin half.

### Articles about the stall, or just mentioning it

Ranked **title match** > **several mentions** > newest. The popup lists title matches, and puts one-line mentions under "Also mentioned in N articles". Up to 12 articles per stall.

## 4. Pins, places and merging

A **pin** is a venue; its popup lists **stalls**. Merging joins pins and never merges stalls, so two real stalls in one hawker centre stay two stalls.

### Why the same place gets two pins

| Cause | Example | Fix |
|---|---|---|
| The same address written two ways | "Swee Guan Hokkien Mee, Geylang Road, Aljunied" and "5 Lorong 29 Geylang" | `"same_place"` group |
| A street address misread | "92 Lor 4 Toa Payoh" read as "4 Toa Payoh" (Kim Keat Court, 17 Ah Ong posts landed there) | `"same_place"` group |
| A wrong hand-written alias | `"ah ong hokkien mee": "4 Lorong 7 Toa Payoh"` sent every Ah Ong post to the wrong block | Fix the alias; Ah Ong is at Blk 68 Geylang Bahru |
| A venue named, not addressed | "Golden Mile Complex, 5001, Beach Road" and "505 Beach Road Golden Mile Food Centre" | `"same_place"` group |
| A postal code only | `208953, Kallang` and `Hwa Heng Beef Noodle, 290 Jalan Besar` | `"same_place"` group |
| A vague address that geocodes to a district centre | "660 Punggol", "Blk660 Punggol edgedale plains" became `Punggol, North-east Region` (3 posts) beside `660A Edgedale Plains` (5 posts): one coffee shop | `"same_place"` group. A pin whose address is only a region or town name is a candidate for this |

### Merge or keep apart

| Merge | Keep apart |
|---|---|
| Same stall name on both pins | Different stalls in neighbouring buildings: Ah Ong (Blk 68) and 兴荣记 (Blk 69 Geylang Bahru), 57 m |
| Same building (under about 15 m) with matching text | Different stalls, same coffeeshop, unclear (Mim's and Kim's Famous, 11 m) |
| The same address with a different suffix ("Market" / "Food Centre") | Different markets on one street (Old Airport Rd 17 and 51) |

To find candidates: `python3 extractor/duplicate_pins.py`. It lists pairs within 150 m that share a stall name, share a building, or have a free-text address that matches a neighbour. It never merges. Confirm by looking at the signboards (`sign_reads.json` evidence) and post texts, then add the addresses to a `"same_place"` group; the first address is kept.

**A hand-written alias is the highest-priority rule and the most dangerous.** Check any alias against the signboard evidence (`output/derived/sign_reads.json`) before trusting it. Still unchecked: `"kim keat hokkien mee": "511 Bishan Street 13"`.

**Check a pin's address for generality.** A pin titled with a region (`Punggol, North-east Region`) or just `Singapore` is a failed geocode, not a place.

## 5. Cleaning article text

Seth Lui and similar sites repeat other articles inside a page. These produced duplicate excerpts and false matches until stripped (`clean_html` in `press.py`):

- Related-post cards, "People also read", the RSS footer ("The post ... appeared first on ...")
- "Also read:" lines and parentheticals "(Also read: ...)"
- Variants: a `<p>` with attributes, `<br />`, the colon outside the tags
- Illegal control characters in feeds (Lady Iron Chef page 198): strip them, and skip a page that still fails to parse

DanielFoodDiary's "Other Related Entries" lists are ignored because they name stalls the article is not about.

## 6. Where to fix what

| Symptom | Likely cause | Fix |
|---|---|---|
| Popup shows the wrong stall name | Name discarded as generic; text name from a comparison; chain mentioned in passing | `real_names`; sign read; the chain rule in §2 |
| Name missing, the signboard is clear | Address-only text name stopped the sign read; or the sign read was dropped as generic | §1 and `real_names` |
| Two pins, one place | Same venue written two ways | `duplicate_pins.py`, then `same_place` |
| One pin, two places | A wrong alias or a merge that was too wide | Check the alias against signboards |
| Press article is about another stall | One-word core too loose | `STOP_CORES`, `ADJECTIVE_CORES`, §3 |
| Real article missing | Strict rule too tight | Loosen for that name only |
| Same article shown twice | Related-post block not stripped | `clean_html` |

After any change: `python3 extractor/stall_names.py` (cached reads, no new calls unless there are unread photos), `python3 extractor/press.py --no-fetch`, `./run.sh map`, then `python3 -m unittest discover -s tests -t .`.
