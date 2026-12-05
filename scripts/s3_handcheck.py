"""The hand check of the removal types: a stratified sample for a person to label, and the
agreement between the rules and the labels.

    python scripts/s3_handcheck.py make [--n 100 --seed 20261205]
    python scripts/s3_handcheck.py score SHEET.csv

``make`` draws removals whose revision was found, about equally from each type a diff can show
(``article_deleted`` has no public diff and ``unknown`` no revision), with a fixed seed. Each
row holds the edition, the diff's link, the tagged link's host and URL (to find it in the
diff), the rule's type, and empty columns for the person's type and a note. No page text and no
account: the person opens each diff in a browser.

``score`` reads the labelled sheet and writes, per type, how many rows the person labelled and
how many agree, the confusion table, and Cohen's kappa.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

OUT = Path("reports/handcheck")
RESULTS = Path("data/interim/s3/results")
HISTORY = Path("data/interim/history/results.jsonl")
PLAN = Path("data/interim/history/plan.jsonl")
TYPES = ("tag_stripped", "revert", "citation_removed", "section_removed", "article_redirected")
ALL_TYPES = (*TYPES, "article_deleted", "unknown")
FIELDS = ["row", "edition", "diff", "link_host", "link_url", "rule_type", "your_type", "note"]


def removals() -> list[dict]:
    tasks: dict[str, dict] = {}
    host: dict[tuple[str, int], str] = {}
    with PLAN.open(encoding="utf-8") as fh:
        for line in fh:
            jb = json.loads(line)
            host[(jb["wiki"], jb["page_id"])] = jb["host"]
            for t in jb["tasks"]:
                tasks[t["key"]] = {"wiki": jb["wiki"], "page_id": jb["page_id"], "url": t["url"]}
    out = []
    with HISTORY.open(encoding="utf-8") as fh:
        for line in fh:
            page = json.loads(line)
            for r in page.get("results", []):
                if r.get("removed_rev") and r.get("removal_type") in TYPES:
                    t = tasks[r["key"]]
                    out.append(
                        {
                            **t,
                            "host": host[(t["wiki"], t["page_id"])],
                            "removed_rev": r["removed_rev"],
                            "rule_type": r["removal_type"],
                        }
                    )
    # one row per removing revision and URL (the same link on a page found twice)
    seen: set[tuple] = set()
    uniq = []
    for r in out:
        k = (r["wiki"], r["removed_rev"], r["url"])
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    return uniq


def allocate(sizes: dict[str, int], n: int) -> dict[str, int]:
    """About n/len(sizes) from each type; a type with fewer gives the rest to the others."""
    take = dict.fromkeys(sizes, 0)
    left = n
    open_types = [t for t in sizes if sizes[t] > 0]
    while left > 0 and open_types:
        share = max(1, left // len(open_types))
        for t in list(open_types):
            add = min(share, sizes[t] - take[t], left)
            take[t] += add
            left -= add
            if take[t] >= sizes[t]:
                open_types.remove(t)
            if left == 0:
                break
    return take


def make(n: int, seed: int) -> dict:
    rows = removals()
    by_type: dict[str, list[dict]] = defaultdict(list)
    for r in sorted(rows, key=lambda r: (r["wiki"], r["removed_rev"], r["url"])):
        by_type[r["rule_type"]].append(r)
    take = allocate({t: len(by_type[t]) for t in TYPES}, n)
    rng = random.Random(seed)
    chosen = []
    for t in TYPES:
        chosen += rng.sample(by_type[t], take[t])
    rng.shuffle(chosen)
    OUT.mkdir(parents=True, exist_ok=True)
    sheet = OUT / "removal_handcheck.csv"
    with sheet.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for i, r in enumerate(chosen, 1):
            w.writerow(
                {
                    "row": i,
                    "edition": r["wiki"],
                    "diff": f"https://{r['host']}/w/index.php?diff={r['removed_rev']}",
                    "link_host": r["url"].split("/")[2] if "//" in r["url"] else "",
                    "link_url": r["url"],
                    "rule_type": r["rule_type"],
                    "your_type": "",
                    "note": "",
                }
            )
    summary = {
        "removals_found": len(rows),
        "by_type": {t: len(by_type[t]) for t in TYPES},
        "sample": take,
        "sample_editions": dict(Counter(r["wiki"] for r in chosen).most_common()),
        "seed": seed,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "handcheck_sample.json").write_text(json.dumps(summary, indent=1))
    return summary


def kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Cohen's kappa of (rule, person) labels."""
    n = len(pairs)
    if not n:
        return None
    po = sum(a == b for a, b in pairs) / n
    ra = Counter(a for a, _ in pairs)
    rb = Counter(b for _, b in pairs)
    pe = sum(ra[k] * rb[k] for k in set(ra) | set(rb)) / (n * n)
    return None if pe == 1 else round((po - pe) / (1 - pe), 3)


def score(path: Path) -> dict:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["your_type"].strip()]
    pairs = [(r["rule_type"], r["your_type"].strip()) for r in rows]
    unknown_labels = sorted({b for _, b in pairs if b not in ALL_TYPES})
    per_type = {}
    for t in TYPES:
        sub = [(a, b) for a, b in pairs if a == t]
        per_type[t] = {"labelled": len(sub), "agree": sum(a == b for a, b in sub)}
    out = {
        "labelled": len(pairs),
        "agree": sum(a == b for a, b in pairs),
        "kappa": kappa(pairs),
        "by_rule_type": per_type,
        "confusion": {f"{a} -> {b}": c for (a, b), c in sorted(Counter(pairs).items())},
        "labels_outside_the_types": unknown_labels,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "handcheck_agreement.json").write_text(json.dumps(out, indent=1))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--n", type=int, default=100)
    m.add_argument("--seed", type=int, default=20261205)
    s = sub.add_parser("score")
    s.add_argument("sheet")
    args = ap.parse_args()
    res = make(args.n, args.seed) if args.cmd == "make" else score(Path(args.sheet))
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
