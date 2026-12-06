"""The numbers the card and the method carry forward (answers 3 and 5 to the last session):

    python scripts/s4_numbers.py

- English time to removal over every article link the filter route saw added, whether or not
  it reached a snapshot: the shares removed within a day, a week and 30 days, links still
  present censored (Kaplan-Meier); and the median of the links that never reached a snapshot,
  with that condition;
- the filter route's monthly coverage of the dated English additions (ranges and pooled);
- the English series: articles (counted and scaled for deleted revisions) and other pages,
  counted by namespace (user pages counted, never listed); means before and after the
  guideline of 20 March 2026;
- the links no snapshot holds, defined: their count, and those added after the last dump.

Writes data/interim/s4/results/numbers.json and english_series_by_namespace.csv.
"""

from __future__ import annotations

import csv
import json
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from chattagcite.survival import removed_within, type_shares_within
from chattagcite.tables import read

TABLES = Path("data/interim/tables")
S3 = Path("data/interim/s3/results")
OUT = Path("data/interim/s4/results")
LAST_SNAPSHOT = datetime(2026, 12, 1, tzinfo=timezone.utc)
#: The day the history read the pages (S3): a link still in its page then is censored there.
HISTORY_READ = datetime(2026, 12, 5, tzinfo=timezone.utc)
BEFORE = ("2025-03", "2026-02")  # twelve months before the guideline's month
AFTER = ("2026-04", "2026-11")  # the full months after it


def days(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 86400


def english_time_to_removal() -> dict:
    filt = [r for r in read(TABLES / "enwiki_filter_additions.parquet") if r["namespace"] == 0]
    links = {
        (r["page_id"], r["url"]): r
        for r in read(TABLES / "links.parquet")
        if r["wiki"] == "enwiki" and r["namespace"] == 0
    }
    rows: list[tuple[float, bool]] = []
    typed: list[tuple[float, str]] = []  # (days, removal type) of each removal followed
    c: Counter = Counter()
    for r in filt:
        t0 = r["timestamp"]
        if r["reached_snapshot"]:
            lk = links[(r["page_id"], r["url"])]
            if lk["status"] == "present":
                if t0 > LAST_SNAPSHOT:  # added again after the last snapshot: unknown since
                    rows.append((0.0, False))
                    c["reached_present_added_again_after_last_snapshot"] += 1
                else:
                    rows.append((days(t0, LAST_SNAPSHOT), False))
                    c["reached_present_censored"] += 1
            elif lk["removed_at"] is not None:
                d = days(t0, lk["removed_at"])
                if d < 0:  # removed before this filter revision added it again: not this life
                    c["reached_removed_before_this_addition"] += 1
                    continue
                rows.append((d, True))
                typed.append((d, lk["removal_type"] or "unknown"))
                c["reached_removed"] += 1
            else:
                last = datetime.combine(lk["last_seen"], datetime.min.time(), timezone.utc)
                rows.append((max(0.0, days(t0, last)), False))
                c["reached_gone_undated_censored_at_last_seen"] += 1
            continue
        st = r["remove_status"]
        if st is None:
            c["added_after_last_dump_not_followed"] += 1
            continue
        if st == "found":
            rows.append((days(t0, r["removed_at"]), True))
            typed.append((days(t0, r["removed_at"]), r["removal_type"] or "unknown"))
            c["no_snapshot_removed"] += 1
        elif st in ("still_in_source", "no_revision_after"):
            rows.append((days(t0, HISTORY_READ), False))
            c["no_snapshot_present_censored"] += 1
        else:  # hidden text: removed at an unknown time, known present only when added
            rows.append((0.0, False))
            c[f"no_snapshot_{st}_censored_at_adding"] += 1
    km = removed_within(rows, [1, 7, 30])
    never = [
        days(r["timestamp"], r["removed_at"])
        for r in filt
        if not r["reached_snapshot"] and r["remove_status"] == "found"
    ]
    return {
        "article_link_rows": len(filt),
        "followed": dict(c),
        "kaplan_meier": km,
        "tag_stripped_among_removed_within": type_shares_within(typed, [1, 7, 30], "tag_stripped"),
        "types_removed_within_30_days": dict(Counter(t for d, t in typed if d <= 30).most_common()),
        "never_reached_a_snapshot_removed": len(never),
        "never_reached_a_snapshot_median_days": round(statistics.median(never), 3),
        "never_reached_a_snapshot_median_hours": round(statistics.median(never) * 24, 1),
        "no_snapshot_links": sum(
            1 for r in filt if not r["reached_snapshot"] and r["remove_status"] is not None
        ),
        "no_snapshot_added_after_last_dump": sum(
            1 for r in filt if not r["reached_snapshot"] and r["remove_status"] is None
        ),
    }


def coverage() -> dict:
    cov = json.loads((S3 / "enwiki_filter_coverage.json").read_text())["by_month"]

    def block(lo: str, hi: str) -> dict:
        months = {m: v for m, v in cov.items() if lo <= m <= hi}
        shares = {m: round(v["filter_saw_revision"] / v["dated"], 4) for m, v in months.items()}
        saw = sum(v["filter_saw_revision"] for v in months.values())
        dated = sum(v["dated"] for v in months.values())
        return {
            "months": shares,
            "lowest": min(shares.values()),
            "highest": max(shares.values()),
            "pooled": round(saw / dated, 4),
            "dated": dated,
            "filter_saw": saw,
        }

    return {"2025_h2": block("2025-07", "2025-12"), "from_2026_07": block("2026-07", "2026-12")}


def english_series() -> dict:
    corr = {r["month"]: r for r in csv.DictReader((S3 / "enwiki_deletion_correction.csv").open())}
    by_month_ns: dict[str, Counter] = defaultdict(Counter)
    for r in read(TABLES / "enwiki_filter_additions.parquet"):
        by_month_ns[r["timestamp"].strftime("%Y-%m")][r["namespace"]] += 1
    rows = []
    for m in sorted(corr):
        ns = by_month_ns.get(m, Counter())
        rows.append(
            {
                "month": m,
                "article_links_counted": int(corr[m]["article_links_counted"]),
                "article_links_scaled": int(corr[m]["article_links_scaled"]),
                "other_pages_counted": sum(v for k, v in ns.items() if k != 0),
                "other_pages_scaled": int(corr[m]["links_scaled"])
                - int(corr[m]["article_links_scaled"]),
                **{f"ns_{k}": v for k, v in sorted(ns.items()) if k != 0},
            }
        )
    keys = sorted({k for r in rows for k in r if k.startswith("ns_")}, key=lambda k: int(k[3:]))
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "english_series_by_namespace.csv").open("w", newline="") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=[
                "month",
                "article_links_counted",
                "article_links_scaled",
                "other_pages_counted",
                "other_pages_scaled",
                *keys,
            ],
            restval=0,
        )
        w.writeheader()
        w.writerows(rows)

    def mean(lo: str, hi: str, col: str) -> float:
        vals = [r[col] for r in rows if lo <= r["month"] <= hi]
        return round(sum(vals) / len(vals), 1)

    other_months = {r["month"]: r["other_pages_counted"] for r in rows}
    return {
        "before": f"{BEFORE[0]} to {BEFORE[1]}",
        "after": f"{AFTER[0]} to {AFTER[1]}",
        "articles_counted_mean": [
            mean(*BEFORE, "article_links_counted"),
            mean(*AFTER, "article_links_counted"),
        ],
        "articles_scaled_mean": [
            mean(*BEFORE, "article_links_scaled"),
            mean(*AFTER, "article_links_scaled"),
        ],
        "other_pages_counted_mean": [
            mean(*BEFORE, "other_pages_counted"),
            mean(*AFTER, "other_pages_counted"),
        ],
        "other_pages_2026_10_and_11": [other_months.get("2026-10"), other_months.get("2026-11")],
        "namespaces_seen": [int(k[3:]) for k in keys],
        "last_full_month": AFTER[1],
        "note": "user pages (namespaces 2 and 3) are counted here, never listed",
    }


def main() -> int:
    out = {
        "computed": date.today().isoformat(),
        "english_time_to_removal": english_time_to_removal(),
        "filter_coverage": coverage(),
        "english_series": english_series(),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "numbers.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
