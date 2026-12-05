"""Regenerate every summary from the final tables, and the sizes of the history's batches.

    python scripts/s3_summaries.py

Writes to data/interim/s3/results/:

- links_summary.json: the listed links by namespace, status and first snapshot, from the final
  ``links`` table (S2's summary was written before the namespaces of deleted pages were filled
  in from the page dumps);
- s2_numbers/: the first numbers again (``scripts/s2_numbers.py``), from the final tables;
- s2_numbers_changes.json: each headline number before and after, where they differ;
- history_sizes.json: the article links the history covers, by batch.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import s2_numbers

from chattagcite.tables import read

TABLES = Path("data/interim/tables")
OUT = Path("data/interim/s3/results")
OLD = Path("data/interim/s2/results_before_s3")


def links_summary(links: list[dict]) -> dict:
    by_ns = Counter(r["namespace"] for r in links)
    art = [r for r in links if r["namespace"] == 0]
    return {
        "links_all_listed": len(links),
        "links_by_namespace": sorted(by_ns.items(), key=lambda kv: -kv[1]),
        "editions": len({r["wiki"] for r in links}),
        "article_links": len(art),
        "articles": len({(r["wiki"], r["page_id"]) for r in art}),
        "article_links_present": sum(r["status"] == "present" for r in art),
        "article_links_gone": sum(r["status"] == "gone" for r in art),
        "article_links_survived_to_first_snapshot": sum(
            r["survived_to_first_snapshot"] for r in art
        ),
        "article_links_after_first_snapshot": sum(not r["survived_to_first_snapshot"] for r in art),
        "article_links_page_gone": sum(not r["page_exists"] for r in art),
        "article_links_left_and_came_back": sum(
            r["snapshots"] < _span(r) for r in art if r["status"] == "present"
        ),
    }


def _span(r: dict) -> int:
    a, b = r["first_seen"], r["last_seen"]
    return (b.year - a.year) * 12 + b.month - a.month + 1


def filter_route_sizes(links: list[dict], additions: list[dict]) -> dict:
    """English filter-route article links that no snapshot holds, by when they were added."""
    en = {(r["page_id"], r["url"]) for r in links if r["wiki"] == "enwiki"}
    snaps = read(TABLES / "snapshots.parquet")
    done = sorted(s["dump_completed_at"] for s in snaps if s["wiki"] == "enwiki")
    first, last = done[0], done[-1]
    art = [a for a in additions if a["namespace"] == 0]
    never = [a for a in art if (a["page_id"], a["url"]) not in en]
    return {
        "filter_article_links": len(art),
        "filter_article_links_in_a_snapshot": len(art) - len(never),
        "never_in_a_snapshot": len(never),
        "never_added_before_first_dump": sum(a["timestamp"] < first for a in never),
        "never_added_between_dumps": sum(first <= a["timestamp"] < last for a in never),
        "never_added_after_last_dump": sum(a["timestamp"] >= last for a in never),
        "filter_all_namespaces_never_in_a_snapshot_listed": sum(
            1 for a in additions if a["page_id"] is not None and (a["page_id"], a["url"]) not in en
        ),
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    links = read(TABLES / "links.parquet")
    additions = read(TABLES / "enwiki_filter_additions.parquet")
    ls = links_summary(links)
    (OUT / "links_summary.json").write_text(json.dumps(ls, indent=1, default=str))
    sizes = {
        "added_after_first_snapshot": ls["article_links_after_first_snapshot"],
        "survived_to_first_snapshot": ls["article_links_survived_to_first_snapshot"],
        "gone": ls["article_links_gone"],
        "articles": ls["articles"],
        **filter_route_sizes(links, additions),
    }
    (OUT / "history_sizes.json").write_text(json.dumps(sizes, indent=1, default=str))
    s2_numbers.OUT = OUT / "s2_numbers"
    s2_numbers.main()
    new = json.loads((OUT / "s2_numbers" / "numbers.json").read_text())
    old = json.loads((OLD / "numbers.json").read_text()) if (OLD / "numbers.json").exists() else {}
    changes = {k: {"before": old.get(k), "after": v} for k, v in new.items() if old.get(k) != v}
    (OUT / "s2_numbers_changes.json").write_text(json.dumps(changes, indent=1, default=str))
    print(json.dumps({"links_summary": ls, "sizes": sizes, "changes": changes}, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
