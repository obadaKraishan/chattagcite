"""The fresh blind hand check of the removal types: 40 removals not in the first 100, drawn with
a new seed from fixed (pool, type) cells, for an out-of-sample estimate of the refined rules.

    python scripts/s4_handcheck.py make     # the rules' commit frozen, the draw, workbook, key
    python scripts/s4_handcheck.py score    # after the person's labels are in

``make`` records the commit that last changed the removal rules (no rule changes after the
labels within 0.1.0), draws from the cells below with ``SEED``, leaves out the first check's 100
rows, and writes reports/handcheck/removal_handcheck_fresh.xlsx (no rules' types, shuffled
rows) and the key, data/interim/s4/handcheck_fresh_key.csv, which nothing prints. It prints
counts only: the population by cell and the plan below. ``score`` writes the agreement (all
rows and rows marked sure, by type with counts and kappa, by pool, and an overall share weighted
by the population's cells) to data/interim/s4/results/handcheck_fresh_agreement.json.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from chattagcite import handcheck

#: Chosen and committed before the draw (P129 step 4).
SEED = 202612051
#: About 15 section_removed, 15 citation_removed and 10 of the other four types; about 15 of the
#: 40 from the English filter route's links that no snapshot holds (it has no article_deleted).
CELLS: dict[tuple[str, str], int] = {
    ("snapshot", "section_removed"): 9,
    ("snapshot", "citation_removed"): 9,
    ("snapshot", "article_deleted"): 2,
    ("snapshot", "article_redirected"): 1,
    ("snapshot", "revert"): 2,
    ("snapshot", "tag_stripped"): 2,
    ("filter_route", "section_removed"): 6,
    ("filter_route", "citation_removed"): 6,
    ("filter_route", "article_redirected"): 1,
    ("filter_route", "revert"): 1,
    ("filter_route", "tag_stripped"): 1,
}
BOOK = Path("reports/handcheck/removal_handcheck_fresh.xlsx")
KEY = Path("data/interim/s4/handcheck_fresh_key.csv")
FIRST_KEY = Path("data/interim/s3/handcheck_key.csv")
OUT = Path("data/interim/s4")
RESULTS = OUT / "results"
RULE_FILES = ("src/chattagcite/history.py", "src/chattagcite/linkhistory.py")


def _s3():
    spec = importlib.util.spec_from_file_location("s3hc", Path("scripts/s3_handcheck.py"))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def freeze() -> dict:
    """The commit that last changed the removal rules, and the files' SHA-256."""
    commit = subprocess.run(
        ["git", "log", "-1", "--format=%H %cI", "--", *RULE_FILES],
        check=True, capture_output=True, text=True,
    ).stdout.split()  # fmt: skip
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", *RULE_FILES], capture_output=True, text=True
    ).stdout.strip()
    if dirty:
        raise SystemExit("the rule files have changes that are not committed")
    out = {
        "rules_commit": commit[0],
        "rules_commit_date": commit[1],
        "files": {f: hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in RULE_FILES},
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "rules_frozen.json").write_text(json.dumps(out, indent=1))
    return out


def make() -> dict:
    if KEY.exists() or BOOK.exists():
        raise SystemExit("the fresh sheet or key exists; a draw is made once")
    frozen = freeze()
    s3 = _s3()
    pool = s3.removals()
    with FIRST_KEY.open(newline="", encoding="utf-8") as fh:
        first = {
            (k["wiki"], int(k["page_id"]), int(k["rev_id"]) if k["rev_id"] else None, k["url"])
            for k in csv.DictReader(fh)
        }
    population = handcheck.population_cells(pool)
    chosen = handcheck.draw_cells(pool, CELLS, SEED, exclude=first)
    guide = [line.replace("removal_handcheck.xlsx", BOOK.name) for line in s3.GUIDE]
    guide[0] = "Hand check of the removal types (the fresh 40)"
    handcheck.write_workbook(chosen, BOOK, guide)
    handcheck.write_key(chosen, KEY)
    summary = {
        "seed": SEED,
        "rules": frozen,
        "rows": len(chosen),
        "first_check_rows_left_out": len(first),
        "plan_by_cell": {f"{p}|{t}": n for (p, t), n in CELLS.items()},
        "population_by_cell": population,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "handcheck_fresh_sample.json").write_text(json.dumps(summary, indent=1))
    (OUT / "handcheck_fresh_population.json").write_text(json.dumps(population, indent=1))
    return summary


def score() -> dict:
    with KEY.open(newline="", encoding="utf-8") as fh:
        key = list(csv.DictReader(fh))
    population = json.loads((OUT / "handcheck_fresh_population.json").read_text())
    labels = handcheck.read_labels(BOOK)
    res = handcheck.score_fresh(labels, key, population)
    res["out_of_sample"] = True
    res["seed"] = SEED
    res["notes_written"] = sum(1 for v in labels.values() if v.get("note"))
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "handcheck_fresh_agreement.json").write_text(json.dumps(res, indent=1))
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("make")
    sub.add_parser("score")
    args = ap.parse_args()
    res = make() if args.cmd == "make" else score()
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
