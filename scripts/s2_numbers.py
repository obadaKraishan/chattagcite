"""The first numbers, as aggregates only (no per-link rows).

    python scripts/s2_numbers.py

Reads the tables in data/interim/tables and writes to data/interim/s2/results/:

- per_edition_month.csv: tagged links (all namespaces, and articles only), articles, links on
  user pages (counted, never listed), and every external link, per edition and snapshot;
- gone_share.csv: per edition and pair of consecutive snapshots, the share of the earlier
  snapshot's tagged links (articles only) that the later one no longer holds;
- enwiki_filter_by_month.csv and enwiki_before_after.json: English additions per month from
  the filter-1346 route, and the months before and after the guideline of 20 March 2026;
- new_links_by_month.csv: new tagged links in articles per edition and snapshot (the
  comparison series for editions without such a guideline);
- top_hosts.csv: the 25 most cited sites in the newest snapshot (articles, all editions);
- numbers.json: the headline totals.
"""

from __future__ import annotations

import csv
import itertools
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import mean

from chattagcite.tables import read

TABLES = Path("data/interim/tables")
OUT = Path("data/interim/s2/results")
GUIDELINE = date(2026, 3, 20)


def write_csv(name: str, rows: list[dict]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / name).open("w", newline="") as fh:
        if not rows:
            return
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def site(host: str) -> str:
    for prefix in ("www.", "m.", "amp.", "mobile."):
        if host.startswith(prefix):
            return host[len(prefix) :]
    return host


def main() -> None:
    snaps = read(TABLES / "snapshots.parquet")
    counts = read(TABLES / "counts.parquet")
    ls = read(TABLES / "link_snapshots.parquet")
    total = {(s["wiki"], s["snapshot"]): s["rows_total"] for s in snaps}

    # 1. per edition and month
    links_all: Counter = Counter()
    links_user: Counter = Counter()
    for c in counts:
        k = (c["wiki"], c["snapshot"])
        links_all[k] += c["links"]
        if c["namespace"] in (2, 3):
            links_user[k] += c["links"]
    art_links: Counter = Counter()
    articles: dict = defaultdict(set)
    links_set: dict = defaultdict(set)
    for r in ls:
        if r["namespace"] == 0:
            k = (r["wiki"], r["snapshot"])
            art_links[k] += 1
            articles[k].add(r["page_id"])
            links_set[k].add((r["page_id"], r["url"]))
    per = []
    for wiki, snap in sorted(total):
        k = (wiki, snap)
        per.append(
            {
                "wiki": wiki,
                "snapshot": snap,
                "tagged_links_all_namespaces": links_all[k],
                "tagged_links_articles": art_links[k],
                "articles_with_tagged_link": len(articles[k]),
                "tagged_links_user_pages": links_user[k],
                "all_external_links": total[k],
                "tagged_per_million_links": round(links_all[k] / total[k] * 1e6, 2)
                if total[k]
                else None,
            }
        )
    write_csv("per_edition_month.csv", per)

    # 2. share gone between consecutive snapshots (articles)
    runs: dict = defaultdict(list)
    for wiki, snap in sorted(total):
        runs[wiki].append(snap)
    gone = []
    for wiki, rs in sorted(runs.items()):
        for a, b in itertools.pairwise(rs):
            before, after = links_set[(wiki, a)], links_set[(wiki, b)]
            if not before:
                continue
            gone.append(
                {
                    "wiki": wiki,
                    "from": a,
                    "to": b,
                    "links_before": len(before),
                    "gone": len(before - after),
                    "new": len(after - before),
                    "share_gone": round(len(before - after) / len(before), 4),
                }
            )
    write_csv("gone_share.csv", gone)

    # new links per month in articles (comparison series)
    new_rows = [
        {"wiki": g["wiki"], "snapshot": g["to"], "new_links_articles": g["new"]} for g in gone
    ]
    write_csv("new_links_by_month.csv", new_rows)

    # 3. English filter route
    fa_path = TABLES / "enwiki_filter_additions.parquet"
    before_after: dict = {}
    if fa_path.exists():
        fa = read(fa_path)
        by_month: dict = defaultdict(lambda: {"links": 0, "revisions": set(), "articles": 0})
        for r in fa:
            m = r["timestamp"].strftime("%Y-%m")
            by_month[m]["links"] += 1
            by_month[m]["revisions"].add((r["rev_id"], r["timestamp"]))
            by_month[m]["articles"] += r["namespace"] == 0
        months = sorted(by_month)
        write_csv(
            "enwiki_filter_by_month.csv",
            [
                {
                    "month": m,
                    "revisions_adding": len(by_month[m]["revisions"]),
                    "tagged_links_added": by_month[m]["links"],
                    "added_in_articles": by_month[m]["articles"],
                }
                for m in months
            ],
        )
        full = [m for m in months if m != "2026-03" and m < "2026-12"]
        pre = [by_month[m]["links"] for m in full if m < "2026-03"]
        post = [by_month[m]["links"] for m in full if m > "2026-03"]
        march = [r for r in fa if r["timestamp"].strftime("%Y-%m") == "2026-03"]
        before_after = {
            "months_before": [m for m in full if m < "2026-03"],
            "months_after": [m for m in full if m > "2026-03"],
            "mean_links_per_month_before": round(mean(pre), 1) if pre else None,
            "mean_links_per_month_after": round(mean(post), 1) if post else None,
            "march_2026_before_20th": sum(r["timestamp"].date() < GUIDELINE for r in march),
            "march_2026_from_20th": sum(r["timestamp"].date() >= GUIDELINE for r in march),
            "note": "Filter 1346 logged hits only until 19 Jul 2025 and tagged from 20 Jul 2025; "
            "both kinds of hit are counted. Hidden and deleted revisions are not.",
        }
        (OUT / "enwiki_before_after.json").write_text(json.dumps(before_after, indent=1))

    # 4. top hosts in the newest snapshot (articles, all editions)
    newest = max(s["snapshot"] for s in snaps)
    hosts: Counter = Counter()
    host_wikis: dict = defaultdict(set)
    for r in ls:
        if r["snapshot"] == newest and r["namespace"] == 0:
            s = site(r["host"])
            hosts[s] += 1
            host_wikis[s].add(r["wiki"])
    write_csv(
        "top_hosts.csv",
        [
            {"rank": i, "site": h, "tagged_links": n, "editions": len(host_wikis[h])}
            for i, (h, n) in enumerate(hosts.most_common(25), 1)
        ],
    )

    latest = [p for p in per if p["snapshot"] == newest]
    numbers = {
        "snapshots": len(snaps),
        "editions": len({s["wiki"] for s in snaps}),
        "newest_snapshot": str(newest),
        "newest": {
            "tagged_links_all_namespaces": sum(p["tagged_links_all_namespaces"] for p in latest),
            "tagged_links_articles": sum(p["tagged_links_articles"] for p in latest),
            "articles_with_tagged_link": sum(p["articles_with_tagged_link"] for p in latest),
            "tagged_links_user_pages": sum(p["tagged_links_user_pages"] for p in latest),
            "editions_with_any": sum(1 for p in latest if p["tagged_links_all_namespaces"]),
            "distinct_sites": len(hosts),
        },
        "by_tag_newest": dict(
            Counter(t for r in ls if r["snapshot"] == newest for t in r["tag"].split("|"))
        ),
        "english_filter": before_after,
    }
    (OUT / "numbers.json").write_text(json.dumps(numbers, indent=1, default=str))
    print(json.dumps(numbers, indent=1, default=str))


if __name__ == "__main__":
    main()
