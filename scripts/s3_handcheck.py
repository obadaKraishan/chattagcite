"""The blind hand check of the removal types: the workbook for a person, the key apart, and
the agreement.

    python scripts/s3_handcheck.py make [--n 100 --seed 20261206]
    python scripts/s3_handcheck.py score [--exclude ROW ... --name FILE.json]
    python scripts/s3_handcheck.py score-after [--exclude ROW ...]   # in-sample, refined rules

``make`` draws removals whose rules' type is known, about equally from each type, with a fixed
seed, from the history results written with the final rules; it writes
reports/handcheck/removal_handcheck.xlsx (no rules' types, shuffled rows) and the key,
data/interim/s3/handcheck_key.csv. ``score`` reads the person's labels from the workbook and
writes the agreement to data/interim/s3/results/handcheck_agreement.json.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

from chattagcite import handcheck
from chattagcite.handcheck import Removal
from chattagcite.tables import filter_key, read

BOOK = Path("reports/handcheck/removal_handcheck.xlsx")
KEY = Path("data/interim/s3/handcheck_key.csv")
RESULTS = Path("data/interim/s3/results")
HISTORY = Path("data/interim/history/results.jsonl")
PLAN = Path("data/interim/history/plan.jsonl")
TABLES = Path("data/interim/tables")
#: Results written from this time on use the final removal rules.
RULES_SINCE = Path("data/interim/history/rules_v2_since.txt")

GUIDE = [
    "Hand check of the removal types",
    "",
    "For each row of the Check sheet: open the link, find the tagged link (Cmd+F the tag, or "
    "the site), and choose the type that fits in the your_type column.",
    "Check the types in the order below and take the first that fits.",
    "The link opens the edit that, by the rules, removed the tagged link: a diff, the left side "
    "before the edit and the right side after. For a deleted article it opens the deletion log "
    "entry instead.",
    "sure: yes or no. note: anything worth saying.",
    "The rows are in random order. The rules' own types are kept in a separate file and compared "
    "with yours afterwards.",
    "This workbook holds no usernames and no page text. The pages you open show usernames: "
    "please don't copy any into a note.",
    "A tracking tag shows that a link passed through a chatbot's interface. It does not show "
    "who added the link, or that any text was written by AI.",
]


def removals() -> list[Removal]:
    since = RULES_SINCE.read_text().strip()
    links = {r["link_id"]: r for r in read(TABLES / "links.parquet")}
    filt = {}
    for a in read(TABLES / "enwiki_filter_additions.parquet"):
        if a["rev_id"] is not None and a["namespace"] == 0:
            filt[filter_key(a["rev_id"], a["url"])] = a
    host = {}
    with PLAN.open(encoding="utf-8") as fh:
        for line in fh:
            jb = json.loads(line)
            host[(jb["wiki"], jb["page_id"])] = jb["host"]
    latest: dict[tuple[str, int], dict] = {}
    with HISTORY.open(encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            latest[(d["wiki"], d["page_id"])] = d
    out = []
    for (wiki, page_id), d in latest.items():
        if d.get("at", "") < since:
            continue
        for r in d.get("results", []):
            t = r.get("removal_type")
            if t not in handcheck.RULE_TYPES:
                continue
            src = links.get(r["key"])
            source = "snapshot"
            if src is None:
                src, source = filt.get(r["key"]), "filter_route"
            if src is None:
                continue
            out.append(
                Removal(
                    wiki=wiki,
                    host=host[(wiki, page_id)],
                    page_id=page_id,
                    url=src["url"],
                    tag=src["tag"],
                    rule_type=t,
                    rev_id=r.get("removed_rev"),
                    title=src.get("title") or "",
                    source=source,
                )
            )
    return out


def make(n: int, seed: int) -> dict:
    pool = removals()
    chosen, take = handcheck.draw(pool, n, seed)
    handcheck.write_workbook(chosen, BOOK, GUIDE)
    handcheck.write_key(chosen, KEY)
    summary = {
        "removals_available": dict(Counter(r.rule_type for r in pool)),
        "sample_by_rule_type": take,
        "rows": len(chosen),
        "sample_editions": dict(Counter(r.wiki for r in chosen).most_common()),
        "sample_sources": dict(Counter(r.source for r in chosen)),
        "seed": seed,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "handcheck_sample.json").write_text(json.dumps(summary, indent=1))
    return summary


def score(exclude: list[int], name: str) -> dict:
    with KEY.open(newline="", encoding="utf-8") as fh:
        key = list(csv.DictReader(fh))
    labels = handcheck.read_labels(BOOK)
    res = handcheck.score(labels, key, exclude=set(exclude))
    res["notes_written"] = sum(1 for v in labels.values() if v.get("note"))
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / name).write_text(json.dumps(res, indent=1))
    return res


def key_after() -> list[dict]:
    """The key with the rules' types as the latest results give them (after the rules were
    refined on these same rows: an in-sample check, not a new estimate)."""
    with KEY.open(newline="", encoding="utf-8") as fh:
        key = list(csv.DictReader(fh))
    urls: dict[str, str] = {}
    with PLAN.open(encoding="utf-8") as fh:
        for line in fh:
            for tk in json.loads(line)["tasks"]:
                urls[tk["key"]] = tk["url"]
    latest: dict[tuple[str, int], dict] = {}
    with HISTORY.open(encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            latest[(d["wiki"], d["page_id"])] = d
    out = []
    for k in key:
        line = latest[(k["wiki"], int(k["page_id"]))]
        rev = int(k["rev_id"]) if k["rev_id"] else None
        match = [
            r
            for r in line["results"]
            if urls.get(r["key"]) == k["url"] and (r.get("removed_rev") or None) == rev
        ]
        if len({r["removal_type"] for r in match}) != 1:
            raise SystemExit(f"row {k['row']}: no single result in the latest line")
        out.append({**k, "rule_type": match[0]["removal_type"], "rule_type_drawn": k["rule_type"]})
    return out


def score_after(exclude: list[int], name: str) -> dict:
    key = key_after()
    res = handcheck.score(handcheck.read_labels(BOOK), key, exclude=set(exclude))
    res["in_sample"] = True
    res["rows_whose_rules_type_changed"] = sum(k["rule_type"] != k["rule_type_drawn"] for k in key)
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / name).write_text(json.dumps(res, indent=1))
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--n", type=int, default=100)
    m.add_argument("--seed", type=int, default=20261206)
    sc = sub.add_parser("score")
    sc.add_argument("--exclude", type=int, nargs="*", default=[])
    sc.add_argument("--name", default="handcheck_agreement.json")
    sa = sub.add_parser("score-after")
    sa.add_argument("--exclude", type=int, nargs="*", default=[])
    sa.add_argument("--name", default="handcheck_agreement_in_sample.json")
    args = ap.parse_args()
    if args.cmd == "make":
        res = make(args.n, args.seed)
    elif args.cmd == "score":
        res = score(args.exclude, args.name)
    else:
        res = score_after(args.exclude, args.name)
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
