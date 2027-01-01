# hokkien-mee

Visualising Hokkien Mee in Singapore. **[View the live map →](https://jeremychia.github.io/hokkien-mee/)**

Data is extracted from the public Facebook group: [Hokkien Mee (227074250721100)](https://www.facebook.com/groups/227074250721100/)

---

## Setup

### 1. Prerequisites

- Python 3.9+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) (Python package manager)
- A Facebook account (needed for cookies)
- A free [OneMap API account](https://www.onemap.gov.sg/apidocs/register) (needed for mapping)

### 2. Install dependencies

```bash
uv sync
uv run playwright install chromium
```

### 3. Export your Facebook cookies

The scraper needs your browser cookies to access the group.

1. Install the **"Get cookies.txt LOCALLY"** browser extension:
   - [Chrome](https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc)
2. Log into [facebook.com](https://www.facebook.com) in your browser.
3. While on **www.facebook.com**, click the extension icon and **export as Netscape** format.
4. Save the file as `facebook_cookies.txt` in the project root (same level as this README).

> **Note:** Cookies expire after some time. If you get login errors, re-export a fresh cookies file.

### 4. Set up OneMap API credentials

The mapping script uses [OneMap](https://www.onemap.gov.sg/) to geocode addresses.

1. Register for a free account at https://www.onemap.gov.sg/apidocs/register
2. Create `secrets/secrets.py`:

```python
onemap = {
    "email": "your_email@example.com",
    "password": "your_password"
}
```

---

## Quick start

Once setup is complete, run the full pipeline (extract → download images → classify → names → press → prices → map):

```bash
./run.sh
```

Or run individual steps:

```bash
./run.sh extract           # extract posts only
./run.sh extract --pages 20  # extract with options
./run.sh images            # download images only
./run.sh classify          # classify images only
./run.sh names             # find stall names (text + storefront signs)
./run.sh names --limit 20  # try it on 20 images first
./run.sh press             # find food-site articles that mention the stalls
./run.sh press --no-per-stall  # dish searches only (far fewer requests)
./run.sh prices            # find dated prices from press, price-board photos and posts
./run.sh prices --dry-run  # count what is still to read, make no model calls
./run.sh map               # generate map only
./run.sh help              # show usage
```

---

## Usage (manual)

### Extract posts

```bash
# Extract 5 scroll batches of posts (default — good for testing)
uv run python extractor/extract_group.py

# Extract 20 scroll batches
uv run python extractor/extract_group.py --pages 20

# Extract ALL posts (scrolls until no more posts load)
uv run python extractor/extract_group.py --pages 0

# Use a different cookies file
uv run python extractor/extract_group.py --cookies /path/to/cookies.txt

# Debug mode — opens a visible browser window so you can see what's happening
uv run python extractor/extract_group.py --debug

# Backfill mode — keeps scrolling past already-extracted posts to fetch older ones
uv run python extractor/extract_group.py --backfill
```

Output is saved to `output/group_posts.json`.

### Download images

After extracting posts, download all referenced images locally:

```bash
uv run python extractor/download_images.py
```

Images are saved to `output/images/`.

### Manual image tagging (optional)

If you want to correct or supplement the automatic classification:

1. Run the classifier pipeline to generate initial labels:

```bash
./run.sh classify
```

This writes `output/image_labels.csv` and `output/image_labels.json`.

2. Open `output/image_labels.csv` in a spreadsheet editor (Excel, Numbers, LibreOffice Calc), or use the built-in web labeler:

```bash
python label_server.py
# then open http://localhost:8000
```

Edit the `image_type` column with:
   - `noodles`
   - `storefront`
   - `other`

   Set `is_manual` to `true` for any row you manually correct.

3. Save your changes, then re-run the classifier:

```bash
./run.sh classify
```

The classifier automatically:
- **Never overwrites** rows where `is_manual` is `true`.
- **Fine-tunes** a ResNet model on your manual labels (cached — only retrains if the label count changes).
- **Falls back** to zero-shot CLIP (or base ResNet) when no manual labels exist yet.

### Plot on a map

After extracting posts, geocode locations and generate an interactive map:

```bash
uv run python extractor/map_posts.py
```

This will:
1. Extract location info from post text (postal codes, addresses, stall names, check-in locations)
2. Geocode each location using the OneMap API
3. Generate an interactive HTML map at `docs/index.html`

Geocoding results are cached in `output/geocode_cache.json` so subsequent runs are faster.

---

## How it works

### Step 1: Extraction (`extract_group.py`)

Uses [Playwright](https://playwright.dev/) to scrape the public Facebook group in a headless Chromium browser.

1. **Authentication** — loads exported browser cookies (`facebook_cookies.txt`) to access the group as a logged-in user
2. **Scrolling** — auto-scrolls the group feed to load posts (configurable number of scroll batches, or `--pages 0` for all)
3. **Parsing** — extracts structured data from each post:
   - Author name and profile link
   - Post text content
   - Facebook check-in location (if tagged)
   - Image URLs (from Facebook CDN)
   - Reaction counts
   - Comments (author, text, images, timestamp)
   - Post permalink
4. **Output** — saves all posts as JSON to `output/group_posts.json`

### Step 2: Image download (`download_images.py`)

Downloads all referenced images locally before Facebook CDN URLs expire (typically hours to days).

- Reads image URLs from `output/group_posts.json`
- Downloads each image to `output/images/` with deduplication
- Skips already-downloaded images on subsequent runs

### Step 3: Stall names (`stall_names.py`)

Runs after `classify` and before `map`, and finds the name of the stall each post is about:

1. **Text names** — names the location code already recognises in the post ("Shiok HKM", curated aliases). Free.
2. **Sign reads** — for posts with no text name and at least one image labelled `storefront`, a vision model reads the signage. It reports a name only if it can actually read it on a sign, banner, menu or receipt (never from the look of the food), with a confidence. Only `medium`/`high` reads are kept, and generic dish names such as "Hokkien Mee" are discarded.

By default the reads go through the `claude` CLI (`--backend cli`), so they use your Claude Code login and need **no API key**. The binary is found via `$CLAUDE_BIN`, then your `PATH`, then the VS Code extension. The CLI runs from an empty directory with no MCP servers or skills; without that each call loads this project's whole context and costs roughly 200x more (about $0.38 versus $0.002). Use `--backend api` to call the Anthropic API directly instead (needs `ANTHROPIC_API_KEY`, or `anthropic = {"api_key": "..."}` in `secrets/secrets.py`). Reads run 4 at a time (`--workers`), and a full first run is about 650 images, a few dollars at most. Every read is cached in `output/derived/sign_reads.json`, so re-running only reads new images and an interrupted run resumes. `--dry-run` counts what would be read without calling anything.

Results go to `output/derived/stall_names.json`, one record per post: each name with its `source` (`text` or `sign`) and, for signs, the confidence, image and evidence.

How the names are used:

- **Geocoding.** A sign name is one more location candidate (`source: "sign"` in `mentions.jsonl`). It is in the *inferred* tier, tried before the "X HKM" guesses but only after every explicit candidate fails. A sign names a stall but not which outlet, and a chain like Shiok has many; as an explicit candidate it displaced real check-ins.
- **Chains.** A stall with several outlets (Shiok Hokkien Mee) cannot be located from its name: a sign says "Shiok", not which Shiok. Chains are listed under `"chains"` in `extractor/location_overrides.json`, and a sign read of a chain name is never used as a geocoding candidate. Without this, every such photo was pinned to one arbitrary outlet (Beauty World), which inflated that place. The name is still recorded and shown, so a chain appears at every outlet where a check-in, address or text places a post. Add a name to `"chains"` when it turns out to have more than one outlet. Posts that are left with only a chain name end up `unresolved` in `mentions.jsonl`, so `worklist.py` lists them for a manual look.
- **Display.** Each place is titled by the stall its posts name most; up to three stalls are kept per place (the others show as "Also named" in the popup). Spelling variants merge ("Chuan Fried Hokkien Prawn Mee" and "Chuan Hokkien Mee"; "AhJie" and "Ah Jie"). Names that are only an address or repeat the venue ("Golden Mile" at Golden Mile Food Centre) are dropped, and a second or third stall needs at least two posts. Each stall's count is the number of posts naming it.

### Step 4: Press coverage (`press.py`)

Runs after `names` and before `map`. Finds articles on Singapore food sites that mention the stalls, so the map can show what the press has said about each one.

1. **Search.** The sites in `extractor/press_sources.json` run WordPress, whose public REST API has a search endpoint, so no HTML scraping is needed. For each site it searches the dish ("hokkien mee", "hokkien prawn mee", ...) and then each stall that at least two group posts name (`--min-posts`), since a stall can feature in an article that never says "hokkien mee" in its title. A site that refuses (403/404) is skipped for the run after a single request. Requests are one per second and identify the project in the `User-Agent`.
2. **Cache.** Fetched articles and finished queries are kept in `output/press_cache.json` (git-ignored, about 5 MB), so re-runs only fetch what is new. `--no-fetch` re-matches from the cache without any network.
3. **Match.** Only the stalls the map actually shows are matched (the same consolidation as the popup, so venue names such as "Golden Mile" are not stalls). A name is reduced to its distinctive core by dropping dish words: "Chuan Fried Hokkien Prawn Mee" becomes "chuan". A core of two or more words, or two or more Chinese characters, matches on its own. A one-word core needs a dish word within 25 characters after it (immediately after it for "shiok", which is also an everyday word), and very short or common words (`STOP_CORES` in `press.py`) never match. DanielFoodDiary's "Other Related Entries" lists are ignored because they name stalls the article is not about. Add extra spellings under `"aliases"` in `press_sources.json`.
4. **Rank.** Per stall, articles with the stall in their **title** come first (a review or feature), then the ones naming it most, then the newest. At most 12 are kept.

Results go to `output/derived/press.json` (`{stall_key: [{source, source_name, title, url, date, focus, mentions, snippet}]}`). Only the title, link, date and one sentence around the match are kept there; the full text never leaves the local cache. Run `./run.sh press --report` to print every match for review; a wrong match is fixed by tightening that stall's name or adding it to `STOP_CORES`.

**Sites.** Two kinds of source in `press_sources.json`:

- **`api`**: a WordPress site whose REST search we query. Eatbook, DanielFoodDiary, MustShareNews, The Smart Local and The Honeycombers (its API lives under `/singapore/`, and its robots.txt asks for a 3-second crawl delay, set as `"delay"`).
- **`feed`**: a site with no usable search whose RSS feed we walk page by page (`?paged=N`, up to `"max_pages"` back). Lady Iron Chef (its whole history, back to 2007) and Seth Lui (Cloudflare blocks its API, but not its feed; capped at 300 pages, roughly the last 2-3 years). A feed has no search, so only articles that mention a dish word are kept in the cache. A finished walk is marked, and later runs stop at the first page they already know, so they only read what is new. A site that answers with nothing at all is flagged in the log, which usually means a wrong API URL.

Sites that were tried or skipped, and why (also kept under `"skipped"` in `press_sources.json`):

| Site | Why |
|---|---|
| Mothership | Tried: the API and sitemap are behind a Cloudflare 403, and the RSS feed ignores ?paged (always the latest 10 posts, excerpts only), so it cannot be searched or walked. |
| I Eat I Shoot I Post | Not used: robots.txt disallows search URLs, so no searching. Its feed pages (?paged) work but carry only excerpts, so matching would need one page fetch per post; not tried. |
| Miss Tam Chiak | Not tried further: REST API, feed and sitemap all answer 404. |
| Eatwithroy, Ms Skinnyfat, SG Food on Foot | Not tried: the sites did not answer from here (connection errors). |
| 8 Days, Time Out, Tatler Asia, CNA | Not tried: no REST API, feed or search we could use (all 404); only HTML scraping would work, which is fragile and may breach their terms. |
| Straits Times, Today | Not tried: paywalled / login-gated (Today answers 401) and no usable search; coverage of individual hawker stalls is also thin. |
| Burpple, HungryGoWhere, FoodAdvisor | Not tried: Burpple is user reviews in an app with no feed, HungryGoWhere answers 500, FoodAdvisor blocks bots (403). They are listings, not articles. |
| Michelin Guide | Not tried: answers 202 to scripts (bot check); it is a restaurant directory, not articles. |

On the map, a place's popup has an **In the press** section listing the articles about the stalls shown there, each linking to the article.

### Step 5: Prices (`prices.py`)

Runs after `press` and before `map`. Finds what each stall charges for its Hokkien Mee, and **when**: a price is only useful with the date it was true. Three kinds of source, most trusted first:

| Source | Dated by | How good the date is |
|---|---|---|
| **press**: an article that names the stall (the pairs `press.py` matched) | the article's publication date | exact, to the day |
| **storefront**: a photo of a price board in a group post | the post's date | estimated, to the week |
| **post / comment**: someone writing "$5 now" | the post's or the comment's date | estimated, to the week |

1. **Read.** A model reads each source and lists the price of each portion ("Small $4, Medium $5, Large $6", or a plain "$4 / $5 / $6"). Extras and add-ons (extra prawns, squid, lard), drinks and other dishes are left out, and so are promotions and limited-time deals ("$2 on Labour Day"), stripped-down versions ("kosong" noodles) and set meals: the aim is the regular price of the usual plate. For a press article about the stall the whole article is read; for a roundup only the text around each mention of the stall, so other stalls' prices are not mixed in. Posts are read together with their comments. A date the source itself states ("new prices from 1 Mar 2026") is kept as `as_of`. Press and posts are only sent when they contain something shaped like a price (`$5`, `S$5.50`, `5 bucks`, `5块`); every storefront photo is read, since any may carry a board.
2. **Check.** The numbers are verified by code, not trusted. For press and posts the quote the model gives must appear in the source text and every amount must appear inside that quote; every amount must be a plausible plate (S$2 to S$60); a read the model marks low-confidence is cached but never published. A photo cannot be checked against text, so each photo read keeps the board text the model transcribed, and `--report` prints it beside the amounts so you can compare them with the picture.
3. **Date.** Facebook only shows "4w" or "2 days ago", so a post's date is the scrape time minus that age, stored with a `date_precision` ("week" means plus or minus a week); the map shows it as "c. Jan 2026". A comment is dated by its own age label, so a commenter's "now $6" gets a newer date than the post. Press dates come straight from the article.
4. **Current price.** Per stall, the newest dated observation, except that a more trusted source (press, then photo, then post, then comment) within 45 days of it wins. For a stall with several outlets (one that appears at two or more places on the map, or is listed under `"chains"` in `location_overrides.json`) a photo or post at *this* outlet outranks press, because press is about the stall and cannot say which outlet it means. An undated observation is kept in the history but is never the current price. The full history stays, so a rise ($3/$4/$5 in 2019, $4/$5/$6 in 2025) is visible.

Reads are cached in `output/derived/price_reads.json`, keyed by source and a hash of its input and prompt, so a re-run only reads what is new or changed (a new comment, a rewritten article, an edited prompt). A read that has gone stale stays in use until it is redone (for text, only the prices whose quote is still in the text), so a usage limit or a failed run never makes prices disappear; the run stops cleanly when it hits a limit and carries on next time. Results go to `output/derived/prices.json`, a list of observations, newest first: `{id, source, stall_key, stall, post_key, date, date_precision, as_of, confidence, prices: [{label, amount, quote}], board_text, url}`. A press price is attached to a place by stall, a photo or post price by the post, so one outlet of a chain does not show another's price.

**Where each price comes from.** Every observation carries what is needed to check it by hand:

| Field | What it tells you |
|---|---|
| `url` | press: the article. photo, post, comment: the Facebook post (the group is public) |
| `title`, `source_name` | press only: the article headline and outlet |
| `image_id` | photo only: which photo of the post (`output/images/<image_id>.jpg`; `_0` is the first) |
| `prices[].quote` | the exact words or board line the amount was read from. In the popup it is the tooltip on each price |
| `board_text` | photo only: the price lines the model transcribed, to compare with the picture |
| `date`, `date_precision` | when the price was true: `day` (press), `week` (a Facebook post, from "4w"), or other units Facebook rounded to |
| `as_of` | a date the source states itself ("new prices from 1 Mar 2026"), kept as written |
| `confidence` | the model's own rating; `low` is never published |

**Audit.** Every run ends by auditing the published file against the original sources, independently of the read-time checks: each quote must still be in the *full* article or post (not just the excerpt the model saw), each amount in its quote, each press date must be the article's, and every observation needs a link and a date. It prints `Audit clean`, or lists what failed. The same checks are covered by `tests/test_prices.py`.

**Known limits.**

- Photo amounts are read by a model and cannot be checked against text. In a spot check of 14 boards against the photos every amount matched, and the model is told that cents are often printed as small raised digits ($5⁵⁰ is $5.50); but a blurred board can still be misread, which is what `board_text` and `--report` are for.
- A press article's date is its publication date. A roundup that was updated later may carry older prices, and an article may quote a price that has since changed.
- A post or photo is dated by when it was *shared*, not when the price was set; a photo of an old board posted today looks new. Dates are estimated to the week.
- Single amounts in posts ("$5 plate") are what one diner paid, not a full price list, so they are weak evidence. They rank below photos and press.
- A long menu of different dishes (more than five prices on one board) is summarised on the card as "from $X" rather than a range.
- A stall whose name was not read has its prices attached to the place by post, with no stall name.

```bash
./run.sh prices                  # read what is new, then rebuild prices.json
./run.sh prices --dry-run        # count what is still to read
./run.sh prices --only press     # press | storefront | post
./run.sh prices --limit 20       # at most 20 new reads (to try it)
./run.sh prices --no-read        # rebuild from the cache, no model calls
./run.sh prices --report         # print every observation with its quote and link
```

Like `names`, it uses the `claude` CLI by default (your Claude Code login, no key), or `--backend api` with `ANTHROPIC_API_KEY`. Photos use a larger model than text by default (`--image-model`, `--text-model`).

On the map, the price is on each sidebar card and at the top of the popup, with its date and a link to the source; earlier prices fold below it, and **Source text** under the current price reveals the exact words (or the transcribed board) it was read from, by tap or keyboard. A card's last line is posts, rating and the number of press articles; likes appear only while the list is sorted by **Liked**, and the postal code is left to the popup and search. The popup's **In the press** section follows directly, and each article shows the price it quoted. The Price pills filter the list and the map (the hint says how many stalls have no price listed), and **Cheapest** sorts by the plain-plate price.

**Price index.** Switch between the cheapest plate and **Small / Medium / Large** so each size is compared with its own size. A size comes from the label on the board or menu ("Small", "M", 小); most boards print bare numbers, so those are read by position, smallest first (57 of the 58 labelled lists are in that order): three prices are S/M/L, two are S and L, and longer lists, one-price boards, extra-large and "big prawn" lines are not assigned. A size's then-vs-now figure needs at least 3 matched stalls. The **Price index** button in the top bar opens a pop-up (`prices.price_index`, shipped in the map's bootstrap data as `price_index`). The unit is the *entry price*, the cheapest regular plate a stall lists. It shows (1) today's median, quartiles and a distribution across stalls' current prices, with shortcuts that apply the price filter; (2) **same stalls, then vs now**, the like-for-like inflation figure, taken from stalls priced by press or a storefront photo at least 300 days apart (median change, how many stayed level or rose, and every pair listed); and (3) the median entry price reported per year, left out for years with fewer than 3 readings. Posts and comments are excluded from (2) and (3) because they quote one portion, not a price list. The per-year view mixes different stalls in different years, so it is a guide rather than a trend, and the pre-2023 years rest on a handful of articles; the pop-up says so. A stall priced years apart by a misread or a different dish can add noise, which is why the headline is a median.

### Step 6: Geocoding & mapping (`map_posts.py`)

Transforms raw posts into an interactive map through a multi-stage pipeline:

#### Location extraction
For each post, extracts location candidates from multiple sources:
1. **Facebook check-in** — the `location` field if the author tagged a place
2. **Postal codes** — 6-digit Singapore postal codes found in post text
3. **Known stall aliases** — a curated dictionary mapping colloquial names (e.g. "Kim Keat Hokkien Mee") to geocodable addresses
4. **Street addresses** — regex patterns for Singapore address formats (Block/Blk + street, Lorong patterns)
5. **Singapore abbreviations** — expands common shorthand (AMK → Ang Mo Kio, TPY → Toa Payoh, etc.)
6. **Sign names** — stall names read off storefront photos by Step 3 (inferred tier; see above)

#### Geocoding (two-phase)
Each location candidate is geocoded with caching to avoid redundant API calls:
1. **OneMap API** (primary) — Singapore government geocoder, accurate for local addresses, HDB blocks, and hawker centres
2. **Nominatim/OpenStreetMap** (fallback) — knows POIs, restaurants, and landmarks that OneMap may not index

Every post gets a row in `output/derived/mentions.jsonl` recording its candidates and outcome (`resolved`, `unresolved`, or `no_candidates`), so failures can be inspected and counted rather than guessed at. A resolved row also carries a `source`: whether the place that matched came from the post's `text`, its `checkin`, a `comment` (comments may only supply addresses, never bare names), a `sign` (a name read off a photo) or a `guess` (a name inferred from the text). Signs and guesses are tried only after every explicit candidate fails.

**One place pinned twice.** The same venue can get two pins when posts spell its address differently ("Swee Guan Hokkien Mee, Geylang Road" and "5 Lorong 29 Geylang"). List the likely cases with `python3 extractor/duplicate_pins.py`, check each (same venue? same signboard?), then add the addresses to a `"same_place"` group in `location_overrides.json`; the first address is the one kept. Merging joins pins, never stalls: a popup still lists every stall by name, so two real stalls in one hawker centre stay two stalls. Different stalls in neighbouring buildings (Ah Ong at Blk 68 and 兴荣记 at Blk 69 Geylang Bahru) are left as separate pins.

**One post in the wrong place, or not about a stall.** Some posts geocode to a place they are not about: a review that compares its stall with another ("on par with Hokkien Mee Club at Newton") resolves to the comparison, and a post about the map itself resolves to whatever address a commenter mentioned. Two per-post overrides in `location_overrides.json` fix these one post at a time, using the post's ID (the number in its link):

- `post_places`: `{"post", "address", "names"?, "note"}` pins the post to the place whose address contains `address` (another post must already have resolved there, and the piece must match exactly one place). `names`, when given, replaces the stall names read from that post; `[]` says the post names no stall of its own, so the stall it was filed under does not collect its photos and price.
- `excluded_posts`: `{"post", "note"}` keeps the post off the map. Its row in `mentions.jsonl` gets the status `excluded`, so it is still visible in the per-post record.

`post_places` may give `"query"` (a postal code or address to geocode) instead of `"address"`, for a place no other post resolved to: a stall that moved, or a wrong postal code in the post.

**Closed or moving stalls (user reports).** Reports from the form land in a Google Sheet. For a stall that is closed, has moved or is about to, add a `"notices"` entry to `location_overrides.json`: `{"address": "<piece of the place's address>", "status": "closed" | "moved" | "moving", "text": "..."}`. The warning shows on the sidebar card and at the top of the popup. If the new place is known, also pin the posts that are about it with `post_places` + `query`. A notice that matches no place is printed as a warning at the map step.

An override that matches nothing (a mistyped post ID, an address no place has) is printed as a warning at the map step instead of silently doing nothing. After changing one, run `./run.sh map`, then `./run.sh press --no-fetch` and `./run.sh prices --no-read` (they read the mentions and names the map step writes), then `./run.sh map` again.

**Photos of another stall.** A post that compares two stalls ("lunch at Ah Ong vs Come Daily") is pinned to one address, so the other stall's photo would sit in that place's gallery. A photo is left out of a place only when all of these hold (`stall_names.foreign_sign_images`): its signboard is a high-confidence read of a stall shown at a different place; that stall is not one of this place's stalls under another spelling; and the same post also names one of this place's stalls. A post that names only the other stall is about that stall, so its photos stay (the post is then misplaced, which dropping photos would not fix). Signs of stalls seen nowhere else are kept too, since they are usually neighbours in the same hawker centre.

**Stalls named after a block.** A signboard that reads "618 HOKKIEN MEE" or "339 AMK XING RONG JI" names a stall, but a name that starts with a number looks like an address, and a name that repeats the market ("Boon Keng" at Upper Boon Keng Market) looks like the venue. For a high-confidence signboard read, a leading number counts as an address only when nothing follows it, and a name that matches the market is kept when a sign at that place names the dish. Names from post text are judged as before. Without this, the real stall was missing from the list and a stall from another place (Original Simon Road, 11 articles and a $6 press price) was shown at Blk 618 instead.

To see which unresolved names to fix first, run `python3 extractor/worklist.py`. It ranks them by how many posts each affects; one verified entry in `extractor/location_overrides.json` (`"merges": {"Name": "full address"}`) resolves them all.

Results outside Singapore's bounding box (lat 1.15–1.47, lng 103.60–104.05) are rejected.

#### Map generation
1. **Groups** posts by geocoded lat/lng into unique stall locations
2. **Sorts** locations by post count (most discussed first), then alphabetically
3. **Builds** a JSON data payload with metadata and all locations/posts, each location with its consolidated `stalls` (`[{"name", "count"}]`) and its `postal` code. OneMap addresses already contain the postal code; for the rest (Nominatim results) it is looked up from the coordinates with OneMap's reverse geocoder and cached in `output/postal_cache.json`. That lookup returns the nearest building within 40 m, so it is best-effort: usually the venue itself, occasionally a neighbouring building. The `address` text, and so the place ID, is never changed by it
4. **Injects** the data into `extractor/map_template.html` by replacing placeholders:
   - `__MAP_DATA__` → JSON payload with all locations and posts
   - `__GROUP_URL__` → Facebook group URL for attribution links
5. **Outputs** the final `docs/index.html` — a single HTML file with embedded CSS, JS, and data

### Map features

The generated map (`docs/index.html`) includes:

- 🗺️ **Interactive map** — Leaflet 1.9.4 with OneMap's Grey tiles, so the stall pins stand out, and MarkerCluster
- 📍 **Custom markers** — Hokkien Mee bowl icon for each stall location
- ⭐ **Sentiment ratings** — star ratings (1-5) based on comment sentiment analysis
- 🏷️ **Stall name first, address second** — a place is titled by the stall its posts name most (e.g. "Chuan Fried Hokkien Prawn Mee"), with the address and **postal code** underneath ("Singapore 370080" in the popup, the shorter "(S) 370080" on the narrow sidebar card), since the postal code is what people navigate by. Other stalls named there appear in the popup ("Also named"). Places with no stall name fall back to the venue name from the address.
- 🔍 **Location search** — filter the list and the map by location or stall name, and move the map to the matches
- 📡 **"Near me" geolocation** — uses browser Geolocation API with haversine distance calculation, sorts stalls by proximity
- 🖼️ **Photo thumbnails** — sidebar cards show actual food photos from posts
- 💬 **Rich popups** — click a marker to see all posts for that location with images, reactions, and Facebook links
- 🔗 **Image lightbox** — click any photo to enlarge
- 📊 **Metadata badge** — shows total posts, locations, and average rating with privacy tooltip
- 📱 **Responsive** — works on mobile with collapsible sidebar; on a phone a stall opens in a sheet from the bottom, so the map and the pin stay in view
- ♿ **Accessibility** — high-contrast mode, keyboard navigation, reduced motion support, ARIA labels
- 🔎 **Readable without scripts** — the page ships a plain list of every stall (name, address, latest price with its month and source, rating, press) so search engines and AI tools that don't run JavaScript can read it. The script swaps it for the cards. Member names and post text are left out. An "About this map" section under the sidebar explains how places, names, prices and ratings are found.
- 🧾 **Structured data and sitemap** — a schema.org list of open places (closed and moved ones are left out), a canonical link, and `docs/sitemap.xml` dated by the last rebuild. GitHub Pages serves a project site under a subpath, so submit the sitemap in Google Search Console: crawlers don't read a `robots.txt` there.

---

## Output format

`output/group_posts.json` contains an array of post objects:

```json
{
  "extracted_at": "2026-02-18T12:00:00+00:00",
  "group_url": "https://www.facebook.com/groups/227074250721100/",
  "total_posts": 42,
  "posts": [
    {
      "post_id": "123456789",
      "author": "Author Name",
      "author_link": "https://www.facebook.com/groups/.../user/123/",
      "timestamp": "4d",
      "extracted_at": "2026-02-18T12:00:00.000Z",
      "text": "Best hokkien mee at ...",
      "location": "Chuan Fried Hokkien Prawn Mee 川炒福建虾面",
      "images": ["https://scontent..."],
      "reactions": "15 reactions; see who reacted to this",
      "comments": [
        {
          "author": "Commenter Name",
          "author_link": "https://www.facebook.com/groups/.../user/456/",
          "text": "I agree!",
          "images": [],
          "timestamp": "4 days ago"
        }
      ],
      "post_link": "https://www.facebook.com/groups/.../posts/123456789/"
    }
  ]
}
```

- **`timestamp`** is Facebook's relative time (e.g. "4d", "6h"). Use **`extracted_at`** on each post (and at the top level) to calculate the actual date.
- **Image URLs expire** after a few hours/days. Run `download_images.py` soon after extraction to save them locally.

---

## Tests

```bash
python3 -m unittest discover -s tests -t .
```

The location tests compare against a frozen sample (`tests/fixtures/`), not the live scrape. If you change extraction on purpose, regenerate the golden file with `UPDATE_GOLDEN=1 python3 -m unittest tests.test_location_candidates` and review the diff.

---

## GitHub Pages deployment

The map is designed to be hosted on GitHub Pages directly from the `docs/` folder.

### Enable GitHub Pages

1. Go to your repo **Settings → Pages**
2. Under **Source**, select **Deploy from a branch**
3. Set branch to **main** and folder to **/ docs**
4. Click **Save**

The map will be live at `https://<username>.github.io/hokkien-mee/` within a few minutes.

Every time you push an updated `docs/index.html`, the site is automatically redeployed.

---

## Project structure

```
hokkien-mee/
├── README.md
├── pyproject.toml
├── run.sh                  ← run pipeline (extract → images → classify → names → press → prices → map)
├── label_server.py         ← web UI for manual image labeling
├── .gitignore
├── facebook_cookies.txt    ← you create this (git-ignored)
├── secrets/
│   └── secrets.py          ← you create this (git-ignored)
├── extractor/
│   ├── extract_group.py    ← extracts posts + comments to JSON
│   ├── download_images.py  ← downloads images locally
│   ├── classify_images.py  ← classifies images (noodles / storefront / other)
│   ├── press.py            ← finds food-site articles that mention each stall (WordPress search + offline matching)
│   ├── prices.py           ← reads dated prices from press, price-board photos and posts, and checks the amounts
│   ├── duplicate_pins.py   ← lists pins that may be one place, for review
│   ├── press_sources.json  ← the sites searched, search terms and stall aliases
│   ├── stall_names.py      ← finds each post's stall name (text, or signage read from storefront photos) and consolidates names per place
│   ├── posts.py            ← typed Post model: the one place raw scraper JSON is parsed and cleaned
│   ├── locations.py        ← pure location-candidate extraction (no network)
│   ├── geocoding.py        ← OneMap / Nominatim lookups + on-disk cache (all network I/O)
│   ├── places.py           ← place identity: coord grouping, canonical address, place_id
│   ├── mentions.py         ← per-post outcome record written to output/derived/
│   ├── worklist.py         ← ranks unresolved place names by posts affected
│   ├── sentiment.py        ← keyword sentiment scoring per location
│   ├── site_builder.py     ← groups posts into locations and renders the site
│   ├── map_posts.py        ← orchestrates the stages above (config + main); stages after load_posts() only see Post objects
│   ├── map_template.html   ← HTML/CSS/JS template for the map
│   └── location_overrides.json ← curated stall name → address mappings
├── docs/
│   ├── index.html          ← interactive map (deployed to GitHub Pages)
│   └── label_images.html   ← image labeling UI (served by label_server.py)
├── tests/                  ← unit + golden-master tests (python3 -m unittest discover -s tests -t .)
└── output/                 ← created automatically
    ├── group_posts.json    ← raw extracted data (version controlled, never edited by later stages)
    ├── derived/mentions.jsonl ← one row per post: resolved / unresolved / no_candidates + candidates
    ├── derived/stall_names.json ← stall names found per post (text and sign), read by the map step
    ├── derived/sign_reads.json  ← cache of every storefront image read (so re-runs cost nothing)
    ├── derived/press.json  ← articles that mention each stall (title, link, date, one-sentence excerpt), read by the map step
    ├── derived/prices.json ← dated price observations per stall/post, read by the map step
    ├── derived/price_reads.json ← cache of every price read (so re-runs cost nothing)
    ├── press_cache.json    ← fetched article text + finished queries (git-ignored)
    ├── postal_cache.json   ← reverse-geocoded postal codes for places whose address has none
    ├── geocode_cache.json  ← cached geocoding results (git-ignored)
    └── images/             ← downloaded images (git-ignored)
```
