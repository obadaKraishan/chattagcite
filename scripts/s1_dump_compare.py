"""Compare the dump's tagged links with the search counts, and the March run with December's.

Writes data/interim/s1/dump_compare.json (aggregates only).
"""

from __future__ import annotations

import collections
import csv
import json
from pathlib import Path

OUT = Path("data/interim/s1")
WIKIS = ["fywiki", "kywiki", "slwiki"]
NEW, OLD = "20261201", "20260301"


def load(wiki: str, run: str) -> list[dict]:
    with (OUT / "links" / f"{wiki}-{run}.csv").open() as fh:
        return list(csv.DictReader(fh))


def main() -> None:
    search = collections.defaultdict(dict)
    with (OUT / "search_counts.csv").open() as fh:
        for r in csv.DictReader(fh):
            search[r["dbname"]][r["tag"]] = int(r["totalhits"] or 0)
    summary = {}
    for wiki in WIKIS:
        with (OUT / "links" / f"{wiki}-{NEW}+{OLD}-pages.csv").open() as fh:
            pages = {int(r["page_id"]): r for r in csv.DictReader(fh)}
        entry = {}
        keys = {}
        for run in (NEW, OLD):
            rows = load(wiki, run)
            keys[run] = {(int(r["page_id"]), r["url"]) for r in rows}
            ns = collections.Counter()
            by_tag_pages = collections.defaultdict(set)
            by_tag_pages_ns0 = collections.defaultdict(set)
            for r in rows:
                p = pages.get(int(r["page_id"]), {})
                nsv = p.get("ns", "?") if p.get("missing") != "True" else "missing"
                ns[nsv] += 1
                for t in r["tags"].split("|"):
                    by_tag_pages[t].add(r["page_id"])
                    if nsv == "0":
                        by_tag_pages_ns0[t].add(r["page_id"])
            entry[run] = {
                "links": len(rows),
                "distinct_urls": len({r["url"] for r in rows}),
                "pages": len({r["page_id"] for r in rows}),
                "links_by_namespace": dict(ns),
                "pages_by_tag": {t: len(v) for t, v in by_tag_pages.items()},
                "ns0_pages_by_tag": {t: len(v) for t, v in by_tag_pages_ns0.items()},
                "links_by_tag": dict(collections.Counter(r["tags"] for r in rows)),
                "placement": dict(collections.Counter(r["placement"] for r in rows)),
                "wrapper": dict(collections.Counter(r["wrapper"] for r in rows)),
                "exact_case": dict(collections.Counter(r["exact_case"] for r in rows)),
                "top_domains": collections.Counter(r["domain"] for r in rows).most_common(5),
                "distinct_domains": len({r["domain"] for r in rows}),
            }
        entry["search_4dec_articles_by_tag"] = {t: n for t, n in search.get(wiki, {}).items() if n}
        old_only = keys[OLD] - keys[NEW]
        entry["links_in_march_gone_by_december"] = len(old_only)
        entry["links_in_both"] = len(keys[OLD] & keys[NEW])
        entry["links_new_since_march"] = len(keys[NEW] - keys[OLD])
        gone_pages = {pid for pid, _ in old_only}
        entry["gone_links_on_missing_pages"] = sum(
            1 for pid, _ in old_only if pages.get(pid, {}).get("missing") == "True"
        )
        entry["gone_links_pages"] = len(gone_pages)
        summary[wiki] = entry
    (OUT / "dump_compare.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
