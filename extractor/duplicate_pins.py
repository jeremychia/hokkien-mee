"""List pins on the built map that may be one real place, for review.

Nothing here merges anything. Pins are venues: merging two pins never merges
stalls, because each popup lists its stalls by name, so two real stalls in
one hawker centre stay two stalls. What we look for is the same venue pinned
twice, usually because one post gave "Swee Guan Hokkien Mee, Geylang Road" and
another gave "5 Lorong 29 Geylang". Confirm a candidate (same venue? same
signboard?) and add it to "same_place" in location_overrides.json.

Run:  python3 extractor/duplicate_pins.py [docs/data.json]
"""
import json
import math
import re
import sys

NEAR_M = 150      # pins this close may be one venue
SAME_BUILDING_M = 15
GENERIC = re.compile(
    r"hokkien|hokken|hokkian|fried|prawn|mee|mie|noodles?|stall|food|centre|center|"
    r"hawker|market|singapore|road|street|avenue|lorong|block|blk|the|and|\d+\w*", re.I)


def metres(a, b):
    return math.hypot((a["lat"] - b["lat"]) * 111000,
                      (a["lng"] - b["lng"]) * 111000 * math.cos(math.radians(a["lat"])))


def words(loc):
    text = " ".join([s["name"] for s in loc["stalls"]] + [loc["address"]])
    return set(re.findall(r"[a-z一-鿿]{4,}", GENERIC.sub(" ", text.lower())))


def candidates(locations):
    """Yield (distance, reason, a, b), strongest reasons first."""
    for i, a in enumerate(locations):
        for b in locations[i + 1:]:
            d = metres(a, b)
            if d > NEAR_M:
                continue
            shared_stall = {s["name"].lower() for s in a["stalls"]} & {s["name"].lower() for s in b["stalls"]}
            no_postal = [x for x in (a, b) if not re.search(r"\d{6}", x["address"])]
            if shared_stall:
                yield d, "same stall name: " + ", ".join(sorted(shared_stall)), a, b
            elif d <= SAME_BUILDING_M:
                yield d, "same building", a, b
            elif no_postal and words(a) & words(b):
                yield d, "free-text address shares " + ", ".join(sorted(words(a) & words(b))), a, b


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "docs/data.json"
    locations = json.load(open(path))["locations"]
    found = sorted(candidates(locations), key=lambda c: c[0])
    for d, why, a, b in found:
        for x in (a, b):
            names = [s["name"] for s in x["stalls"]] or ["(no stall name)"]
            print(f"  {x['id']}  {len(x['posts']):>3} posts  {x['address'][:60]}  {names}")
        print(f"      {d:.0f} m apart — {why}\n")
    print(f"{len(found)} candidate pairs")


if __name__ == "__main__":
    main()
