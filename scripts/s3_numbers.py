"""The history's numbers, as aggregates only (no per-link rows).

    python scripts/s3_numbers.py

Reads the final tables (data/interim/tables), the history's results and the filter route's
compare file, and writes to data/interim/s3/results/:

- additions_by_month.csv: dated additions of tagged article links per month and edition, those
  that survived to the edition's first snapshot apart;
- earliest_additions.csv: per edition, the earliest adding date found and the month with most;
- removal_types.csv: per edition, gone article links by removal type (counts, and shares where
  the edition has at least 30), with the English filter-route links no snapshot holds apart;
- time_to_removal.json: days from the adding to the removing revision (quantiles), overall, by
  type and for the largest editions;
- views_while_present.json: readers of the articles while a tagged link was in them;
- enwiki_deletion_correction.csv: the English filter series per month as counted and scaled by
  the share of the filter's revisions that are still public (decision 7c);
- enwiki_filter_coverage.json: of the English additions the history dated in the filter's
  tagging era, how many the filter route saw;
- history_status.json: what the history found, its calls, and the adding dates before their
  tag existed (errors to look into).
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median, quantiles

from chattagcite.tables import read, read_history, tag_starts

TABLES = Path("data/interim/tables")
OUT = Path("data/interim/s3/results")
HISTORY = Path("data/interim/history/results.jsonl")
COMPARE = Path("data/interim/filter1346/compare.jsonl")
ABUSELOG = Path("data/interim/filter1346/abuselog.jsonl")
#: The filter tags revisions from this day (it only logged before).
TAGGING_ERA = datetime(2025, 7, 20, tzinfo=timezone.utc)
MIN_FOR_SHARE = 30


def write_csv(name: str, rows: list[dict]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / name).open("w", newline="", encoding="utf-8") as fh:
        if rows:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


def q(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    v = sorted(values)
    out = {"n": len(v), "median": round(median(v), 1), "min": round(v[0], 1)}
    if len(v) >= 4:
        p = quantiles(v, n=4)
        out.update(p25=round(p[0], 1), p75=round(p[2], 1))
    if len(v) >= 10:
        out["p90"] = round(quantiles(v, n=10)[-1], 1)
    out["max"] = round(v[-1], 1)
    return out


def main() -> int:
    links = [r for r in read(TABLES / "links.parquet") if r["namespace"] == 0]
    adds = read(TABLES / "enwiki_filter_additions.parquet")
    every_line = [json.loads(x) for x in HISTORY.open(encoding="utf-8")]
    latest_line: dict[tuple[str, int], dict] = {}
    for line in every_line:  # a page worked on again replaces its earlier line
        latest_line[(line["wiki"], line["page_id"])] = line
    hist_lines = list(latest_line.values())
    history = read_history(HISTORY)
    OUT.mkdir(parents=True, exist_ok=True)

    # 1. dated additions by month and edition
    by_month: Counter = Counter()
    survived: Counter = Counter()
    earliest: dict[str, datetime] = {}
    for r in links:
        if r["added_at"] is None:
            continue
        k = (r["wiki"], r["added_at"].strftime("%Y-%m"))
        by_month[k] += 1
        survived[k] += r["survived_to_first_snapshot"]
        if r["wiki"] not in earliest or r["added_at"] < earliest[r["wiki"]]:
            earliest[r["wiki"]] = r["added_at"]
    write_csv(
        "additions_by_month.csv",
        [
            {
                "wiki": w,
                "month": m,
                "links_added": n,
                "survived_to_first_snapshot": survived[(w, m)],
            }
            for (w, m), n in sorted(by_month.items())
        ],
    )
    per_wiki_month: dict[str, Counter] = defaultdict(Counter)
    for (w, m), n in by_month.items():
        per_wiki_month[w][m] = n
    total_by_wiki = Counter({w: sum(c.values()) for w, c in per_wiki_month.items()})
    write_csv(
        "earliest_additions.csv",
        [
            {
                "wiki": w,
                "dated_links": total_by_wiki[w],
                "earliest_added": earliest[w].strftime("%Y-%m-%d"),
                "busiest_month": per_wiki_month[w].most_common(1)[0][0],
                "busiest_month_links": per_wiki_month[w].most_common(1)[0][1],
            }
            for w, _ in total_by_wiki.most_common()
        ],
    )
    all_months = Counter()
    for (_, m), n in by_month.items():
        all_months[m] += n

    # 2. removal types by edition
    types = (
        "tag_stripped",
        "revert",
        "citation_removed",
        "section_removed",
        "article_redirected",
        "article_deleted",
        "unknown",
    )
    gone = [r for r in links if r["status"] == "gone"]
    rt: dict[str, Counter] = defaultdict(Counter)
    for r in gone:
        rt[r["wiki"]][r["removal_type"] or "not_searched"] += 1
    filt_never = [
        a
        for a in adds
        if a["namespace"] == 0 and a["reached_snapshot"] is False and a["removal_type"]
    ]
    for a in filt_never:
        rt["enwiki (filter route, no snapshot)"][a["removal_type"]] += 1
    pooled = Counter()
    for r in gone:
        pooled[r["removal_type"] or "not_searched"] += 1
    rows = []
    for w, c in sorted(rt.items(), key=lambda kv: -sum(kv[1].values())):
        n = sum(c.values())
        row = {"wiki": w, "gone": n}
        for t in (*types, "not_searched"):
            row[t] = c[t]
            row[f"{t}_share"] = round(c[t] / n, 3) if n >= MIN_FOR_SHARE else ""
        rows.append(row)
    write_csv("removal_types.csv", rows)

    # 3. time from adding to removal
    def days(r: dict) -> float | None:
        if r["added_at"] and r["removed_at"]:
            return (r["removed_at"] - r["added_at"]).total_seconds() / 86400
        return None

    dur = [(r, d) for r in gone if (d := days(r)) is not None]
    big = [w for w, _ in Counter(r["wiki"] for r, _ in dur).most_common(8)]
    filt_dur = []
    for a in filt_never:
        if a["removed_at"] and a["rev_id"]:
            filt_dur.append((a["removed_at"] - a["timestamp"]).total_seconds() / 86400)
    ttr = {
        "snapshot_links_all": q([d for _, d in dur]),
        "by_type": {t: q([d for r, d in dur if r["removal_type"] == t]) for t in types},
        "by_edition": {w: q([d for r, d in dur if r["wiki"] == w]) for w in big},
        "enwiki_filter_route_never_in_snapshot": q(filt_dur),
        "note": "Days from the adding revision to the removing revision. Links in an edition's "
        "first snapshot survived to it, so short lives before it are missing from them.",
    }
    (OUT / "time_to_removal.json").write_text(json.dumps(ttr, indent=1))

    # 4. views while present
    with_views = [r for r in links if r["views_while_present"] is not None]
    vw = [r["views_while_present"] for r in with_views]
    views = {
        "article_links": len(links),
        "with_views_while_present": len(with_views),
        "views_sum": sum(vw),
        "per_link": q([float(x) for x in vw]),
        "present_links": q(
            [float(r["views_while_present"]) for r in with_views if r["status"] == "present"]
        ),
        "gone_links": q(
            [float(r["views_while_present"]) for r in with_views if r["status"] == "gone"]
        ),
        "by_edition_sum": dict(
            Counter(
                {
                    w: sum(r["views_while_present"] for r in with_views if r["wiki"] == w)
                    for w in {r["wiki"] for r in with_views}
                }
            ).most_common(15)
        ),
        "note": "Views of the article (user agent, all access) on each day from the adding day "
        "up to the removal day, or to the last full day for a link still present; an article "
        "with several links counts once per link. Wikimedia's bot detection reclassified "
        "traffic from 20 June 2026, so days before and after are not comparable.",
    }
    (OUT / "views_while_present.json").write_text(json.dumps(views, indent=1))

    # 5. English: the filter series as counted and scaled by the share still public
    revs: dict[int, str] = {}
    for line in ABUSELOG.open(encoding="utf-8"):
        h = json.loads(line)
        if h.get("revid"):
            revs[h["revid"]] = h["timestamp"][:7]
    status: dict[int, dict] = {}
    for line in COMPARE.open(encoding="utf-8"):
        e = json.loads(line)
        status[e["rev_id"]] = e
        if e.get("timestamp"):
            revs.setdefault(e["rev_id"], e["timestamp"][:7])
    per = defaultdict(Counter)
    for rev, month in revs.items():
        e = status.get(rev, {})
        per[month]["revisions"] += 1
        per[month]["not_public"] += e.get("status") in ("not_public", "error")
    counted = Counter(a["timestamp"].strftime("%Y-%m") for a in adds)
    counted_art = Counter(a["timestamp"].strftime("%Y-%m") for a in adds if a["namespace"] == 0)
    rows = []
    for m in sorted(per):
        p = per[m]
        public = 1 - p["not_public"] / p["revisions"]
        rows.append(
            {
                "month": m,
                "filter_revisions": p["revisions"],
                "no_longer_public": p["not_public"],
                "share_public": round(public, 3),
                "links_counted": counted[m],
                "links_scaled": round(counted[m] / public) if public else "",
                "article_links_counted": counted_art[m],
                "article_links_scaled": round(counted_art[m] / public) if public else "",
                "history_dated_article_links": by_month[("enwiki", m)],
            }
        )
    write_csv("enwiki_deletion_correction.csv", rows)

    # 6. how much of English additions the filter route saw (tagging era, dated by the history)
    filter_revs = set(status)
    en_dated = [
        r
        for r in links
        if r["wiki"] == "enwiki" and r["added_at"] is not None and r["added_at"] >= TAGGING_ERA
    ]
    seen_by_filter = [r for r in en_dated if r["added_rev_id"] in filter_revs]
    cov_month = defaultdict(Counter)
    for r in en_dated:
        m = r["added_at"].strftime("%Y-%m")
        cov_month[m]["dated"] += 1
        cov_month[m]["filter_saw_revision"] += r["added_rev_id"] in filter_revs
    coverage = {
        "english_article_links_dated_since_2025_07_20": len(en_dated),
        "adding_revision_in_filter_route": len(seen_by_filter),
        "share": round(len(seen_by_filter) / len(en_dated), 3) if en_dated else None,
        "by_add_status": dict(Counter(r["add_status"] for r in en_dated)),
        "by_month": {m: dict(c) for m, c in sorted(cov_month.items())},
    }
    (OUT / "enwiki_filter_coverage.json").write_text(json.dumps(coverage, indent=1))

    # 7. the history's statuses and calls
    res = [r for line in hist_lines for r in line.get("results", [])]
    st = {
        "pages": len(hist_lines),
        "pages_with_error": sum("error" in x for x in hist_lines),
        "tasks": len(res),
        "calls": sum(x.get("calls", 0) for x in every_line),
        "result_lines": len(every_line),
        "add_status": dict(Counter(r["add_status"] for r in res)),
        "remove_status": dict(Counter(r["remove_status"] for r in res if r["remove_status"])),
        "removal_type": dict(Counter(r["removal_type"] for r in res if r["removal_type"])),
        "summary_revert": dict(
            Counter(str(r.get("summary_revert")) for r in res if r["remove_status"] == "found")
        ),
        "article_links": len(links),
        "article_links_dated": sum(r["added_at"] is not None for r in links),
        "article_links_dated_new": sum(
            r["added_at"] is not None and not r["survived_to_first_snapshot"] for r in links
        ),
        "article_links_dated_survived": sum(
            r["added_at"] is not None and r["survived_to_first_snapshot"] for r in links
        ),
        "gone_article_links": len(gone),
        "gone_with_removal_found": sum(r["removed_rev_id"] is not None for r in gone),
        "removal_types_pooled": dict(pooled),
        "filter_route_never_in_snapshot": len(
            [a for a in adds if a["namespace"] == 0 and a["reached_snapshot"] is False]
        ),
        "filter_route_never_in_snapshot_removal_found": sum(
            1 for a in filt_never if a["removed_rev_id"] is not None
        ),
        "earliest_added_overall": min(earliest.values()).isoformat() if earliest else None,
        "dated_additions_by_month_all_editions": dict(sorted(all_months.items())),
        "keys_in_history_not_in_tables": len(
            set(history) - {r["link_id"] for r in links} - {k for k in history if k.startswith("f")}
        ),
    }
    # 8. adding dates before their tag existed: errors to look into
    early = [r for r in links if r["added_before_tag"]]
    early_f = [a for a in adds if a["added_before_tag"]]
    st["added_before_tag"] = {
        "article_links": len(early),
        "by_tag": dict(Counter(r["tag"] for r in early)),
        "by_edition": dict(Counter(r["wiki"] for r in early).most_common()),
        "by_add_status": dict(Counter(r["add_status"] for r in early)),
        "by_month": dict(sorted(Counter(r["added_at"].strftime("%Y-%m") for r in early).items())),
        "survived_to_first_snapshot": sum(r["survived_to_first_snapshot"] for r in early),
        "enwiki_filter_route_rows": len(early_f),
        "tag_starts": {k: v.isoformat() for k, v in tag_starts().items()},
    }
    (OUT / "history_status.json").write_text(json.dumps(st, indent=1))
    print(json.dumps(st, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
