"""Rank unresolved place names by how many posts each would fix.

Reads the mentions file and prints a to-do list: the names the pipeline
found but could not geocode, most-posts-first. Adding one verified entry to
location_overrides.json for a top name resolves every post that mentions it.

Usage:
    python3 extractor/worklist.py [--top 30] [--csv output/derived/worklist.csv]
"""

import argparse
import csv
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping

from mentions import UNRESOLVED, Mention, count_by_source, read_mentions
from posts import Post, load_posts


@dataclass(frozen=True)
class WorkItem:
    name: str  # most common spelling seen
    post_count: int
    sample_link: str  # a post to read when researching the real address


def _norm(name: str) -> str:
    """Grouping key: ignores case, spacing and hyphens/apostrophes, so
    "AhJie", "Ah Jie" and "Ah-Jie" count as one stall. Used only to group;
    the name shown is always a spelling that really appeared."""
    return re.sub(r"[\s\-'’]+", "", name).casefold()


def rank_unresolved(
    mentions: Iterable[Mention], posts_by_key: Mapping[str, Post]
) -> List[WorkItem]:
    """Group unresolved mentions by their first (most specific) candidate."""
    groups: Dict[str, dict] = OrderedDict()
    for m in mentions:
        if m.status != UNRESOLVED:
            continue
        name = m.candidates[0]
        g = groups.setdefault(_norm(name), {"spellings": {}, "keys": []})
        g["spellings"][name] = g["spellings"].get(name, 0) + 1
        g["keys"].append(m.post_key)

    items = []
    for g in groups.values():
        name = max(g["spellings"], key=lambda s: (g["spellings"][s], s))
        post = posts_by_key.get(g["keys"][0])
        items.append(WorkItem(name, len(g["keys"]), post.post_link if post else ""))
    # most posts first; name breaks ties so output is deterministic
    return sorted(items, key=lambda i: (-i.post_count, i.name.casefold()))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--posts", default="output/group_posts.json")
    ap.add_argument("--mentions", default="output/derived/mentions.jsonl")
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--csv", help="also write the full list to this CSV path")
    args = ap.parse_args()

    posts_by_key = {p.key: p for p in load_posts(args.posts)}
    mentions = list(read_mentions(args.mentions))
    items = rank_unresolved(mentions, posts_by_key)

    by_source = count_by_source(mentions)
    if by_source:
        print("Resolved posts by where the matching place came from: "
              + ", ".join(f"{k} {v}" for k, v in by_source.most_common()) + "\n")

    total = sum(i.post_count for i in items)
    print(f"{len(items)} unresolved names covering {total} posts\n")
    for i in items[: args.top]:
        print(f"{i.post_count:4d}  {i.name}")
    if args.csv:
        with open(args.csv, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["post_count", "name", "sample_link"])
            for i in items:
                w.writerow([i.post_count, i.name, i.sample_link])
        print(f"\nWrote {len(items)} rows to {args.csv}")


if __name__ == "__main__":
    main()
