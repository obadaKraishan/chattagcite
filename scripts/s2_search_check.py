"""The search cross-check: articles with a core tag per edition, dump against search.

    python scripts/s2_search_check.py compare                  # no network
    python scripts/s2_search_check.py explain-en --since ISO   # English, about 7 + 3 calls

``compare`` counts, per edition and core tag, the articles (namespace 0) whose links carry the
tag in the newest snapshot (1 Dec 2026), and sets them against CirrusSearch's total hits for
``insource:"utm_source=<tag>"`` in namespace 0, taken on 4 Dec 2026 (1,044 queries; see the
first measurement). ``explain-en`` lists the English search hits, compares the two sets of
pages, and reads the current text of the pages found by one side only (in memory, 50 a call)
to tell why: the tag in a comment or ``nowiki``, an edit since the dump, a link that a template
adds, or a link removed since.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from chattagcite.backfill import read_manifest
from chattagcite.http import Client, Limits
from chattagcite.tables import read

TABLES = Path("data/interim/tables")
SEARCH = Path("data/interim/s1/search_counts.csv")
OUT = Path("data/interim/s2/results")
SNAPSHOT = "2026-12-01"
CORE = ("chatgpt", "openai", "copilot")
VALUE = {"chatgpt": "chatgpt.com", "openai": "openai", "copilot": "copilot.com"}


def dump_articles() -> dict[tuple[str, str], set[int]]:
    out: dict[tuple[str, str], set[int]] = defaultdict(set)
    for r in read(TABLES / "link_snapshots.parquet"):
        if str(r["snapshot"]) != SNAPSHOT or r["namespace"] != 0:
            continue
        for tag in r["tag"].split("|"):
            if tag in CORE:
                out[(r["wiki"], tag)].add(r["page_id"])
    return out


def search_counts() -> dict[tuple[str, str], int | None]:
    with SEARCH.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    return {
        (r["dbname"], r["tag"]): int(r["totalhits"]) if r["totalhits"] not in ("", "None") else None
        for r in rows
        if r["tag"] in CORE
    }


def compare() -> dict:
    dump = dump_articles()
    search = search_counts()
    rows = []
    for key in sorted(set(dump) | {k for k, v in search.items() if v}):
        d, s = len(dump.get(key, ())), search.get(key)
        rows.append({"wiki": key[0], "tag": key[1], "dump_articles": d, "search_articles": s})
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "search_check_by_edition.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    summary: dict = {"snapshot": SNAPSHOT, "search_taken": "2026-12-04T17:43/17:52Z"}
    for tag in CORE:
        mine = [r for r in rows if r["tag"] == tag]
        both = [r for r in mine if r["search_articles"] is not None]
        summary[tag] = {
            "dump_articles": sum(r["dump_articles"] for r in mine),
            "search_articles": sum(r["search_articles"] or 0 for r in mine),
            "editions_dump": sum(1 for r in mine if r["dump_articles"]),
            "editions_search": sum(1 for r in mine if r["search_articles"]),
            "editions_equal": sum(1 for r in both if r["dump_articles"] == r["search_articles"]),
            "editions_dump_more": sum(1 for r in both if r["dump_articles"] > r["search_articles"]),
            "editions_search_more": sum(
                1 for r in both if r["dump_articles"] < r["search_articles"]
            ),
            "largest_gaps": sorted(
                (
                    (r["wiki"], r["dump_articles"], r["search_articles"])
                    for r in both
                    if r["dump_articles"] != r["search_articles"]
                ),
                key=lambda x: -abs(x[1] - x[2]),
            )[:12],
        }
    (OUT / "search_check.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    return summary


COMMENT = re.compile(r"<!--.*?-->", re.S)
NOWIKI = re.compile(r"<nowiki>.*?</nowiki>", re.S | re.I)


def classify(text: str | None, value: str, edited_after_dump: bool, side: str) -> str:
    """Why a page is found by one side only; the text is read here and dropped."""
    needle = f"utm_source={value}"
    if text is None:
        return "page_gone"
    low = text.lower()
    has = needle in low
    visible = needle in COMMENT.sub("", NOWIKI.sub("", text)).lower()
    if side == "search_only":
        if has and not visible:
            return "tag_in_comment_or_nowiki"
        if edited_after_dump:
            return "edited_after_dump"
        if has:
            return "tag_in_source_not_rendered_as_link"
        return "tag_gone_now"
    if not has:
        return "edited_after_dump" if edited_after_dump else "link_from_template"
    return "search_index_lag_or_other"


def explain_en(client: Client) -> dict:
    """English chatgpt.com: the pages one side finds and the other does not, and why."""
    host = "en.wikipedia.org"
    titles: set[str] = set()
    params = {
        "list": "search",
        "srsearch": 'insource:"utm_source=chatgpt.com"',
        "srnamespace": "0",
        "srlimit": "500",
        "srprop": "",
    }  # the default order: with srsort=none the pages of results overlap
    while True:
        data = client.action(host, params)
        titles |= {p["title"] for p in data["query"]["search"]}
        if "continue" not in data:
            break
        params = {**params, **data["continue"]}
    pages = {e["page_id"]: e for e in read_manifest(Path("data/interim/pages/enwiki.jsonl"))}
    dump_ids = dump_articles().get(("enwiki", "chatgpt"), set())
    dump_titles = {pages[i]["title"] for i in dump_ids if i in pages and pages[i]["title"]}
    search_only = sorted(titles - dump_titles)
    dump_only = sorted(dump_titles - titles)
    snapshots = {
        r["wiki"]: r for r in read(TABLES / "snapshots.parquet") if str(r["snapshot"]) == SNAPSHOT
    }
    dumped = snapshots["enwiki"]["dump_completed_at"]
    reasons: dict[str, Counter] = {"search_only": Counter(), "dump_only": Counter()}
    for side, group in (("search_only", search_only), ("dump_only", dump_only)):
        for i in range(0, len(group), 50):
            chunk = group[i : i + 50]
            data = client.action(
                host,
                {
                    "prop": "revisions",
                    "titles": "|".join(chunk),
                    "rvprop": "timestamp|content",
                    "rvslots": "main",
                },
            )
            for p in data["query"]["pages"]:
                if p.get("missing"):
                    reasons[side]["page_gone"] += 1
                    continue
                rev = p["revisions"][0]
                text = rev["slots"]["main"].get("content")
                after = rev["timestamp"] > dumped.strftime("%Y-%m-%dT%H:%M:%SZ")
                reasons[side][classify(text, "chatgpt.com", after, side)] += 1
                del text
    out = {
        "search_titles": len(titles),
        "dump_titles": len(dump_titles),
        "both": len(titles & dump_titles),
        "search_only": len(search_only),
        "dump_only": len(dump_only),
        "reasons": {k: dict(v) for k, v in reasons.items()},
        "dump_completed_at": str(dumped),
    }
    (OUT / "search_check_en.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["compare", "explain-en"])
    ap.add_argument("--since", default="")
    ap.add_argument("--per-minute", type=float, default=60)
    args = ap.parse_args()
    if args.cmd == "compare":
        compare()
        return 0
    if not args.since:
        sys.exit("--since (the session's start) is needed")
    client = Client(
        "data/usage_log.csv",
        limits=Limits(max_calls=40_000, kinds=("action",)),
        since=args.since,
        min_interval=60.0 / args.per_minute,
        respect_quiet=True,
    )
    explain_en(client)
    return 0


if __name__ == "__main__":
    sys.exit(main())
