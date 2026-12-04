"""The search baseline: one CirrusSearch phrase query per edition and tag, total hits only.

Writes to data/interim/s1/: editions.csv (the site matrix), sizes.csv (articles per edition
from Commons' "Data:Wikipedia statistics/data.tab"), and search_counts.csv (one row per
edition and query). It resumes: a pair already in search_counts.csv is not asked again.

    python scripts/s1_search_baseline.py [--core-only | --probes-only]
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from chattagcite import patterns
from chattagcite.http import default_client, now_utc
from chattagcite.wikis import editions, search_count

OUT = Path("data/interim/s1")


def sizes(client) -> dict[str, int]:
    data = client.action(
        "commons.wikimedia.org",
        {
            "prop": "revisions",
            "titles": "Data:Wikipedia statistics/data.tab",
            "rvprop": "ids|timestamp|content",
            "rvslots": "main",
        },
    )
    rev = data["query"]["pages"][0]["revisions"][0]
    tab = json.loads(rev["slots"]["main"]["content"])
    fields = [f["name"] for f in tab["schema"]["fields"]]
    rows = [dict(zip(fields, r, strict=True)) for r in tab["data"]]
    out = {}
    with (OUT / "sizes.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["site", "articles", "source_revid", "source_timestamp"])
        for r in rows:
            site = r.get("site") or r.get("wiki") or ""
            arts = r.get("articles")
            if site and isinstance(arts, int):
                out[site] = arts
                w.writerow([site, arts, rev["revid"], rev["timestamp"]])
    print("size fields:", fields[:12], "rows:", len(rows))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--core-only", action="store_true")
    ap.add_argument("--probes-only", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    client = default_client()
    ed_path = OUT / "editions.csv"
    if ed_path.exists():
        with ed_path.open() as fh:
            eds = [
                (r["dbname"], r["code"], r["host"], r["closed"] == "True")
                for r in csv.DictReader(fh)
            ]
    else:
        eds = [(e.dbname, e.code, e.host, e.closed) for e in editions(client)]
        with ed_path.open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["dbname", "code", "host", "closed"])
            w.writerows(eds)
    size_path = OUT / "sizes.csv"
    if size_path.exists():
        with size_path.open() as fh:
            size = {r["site"]: int(r["articles"]) for r in csv.DictReader(fh)}
    else:
        size = sizes(client)
    open_eds = [e for e in eds if not e[3]]
    print(f"editions: {len(eds)} ({len(open_eds)} open)")

    def articles(e) -> int:
        host = e[2]
        return size.get(host.removesuffix(".org"), 0)

    open_eds.sort(key=lambda e: -articles(e))
    largest = open_eds[:20]
    print("20 largest:", [e[1] for e in largest])
    counts_path = OUT / "search_counts.csv"
    done = set()
    if counts_path.exists():
        with counts_path.open() as fh:
            done = {(r["dbname"], r["tag"]) for r in csv.DictReader(fh)}
    new = not counts_path.exists()
    with counts_path.open("a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["time", "dbname", "host", "tag", "query", "totalhits", "warning"])
        jobs = []
        if not args.probes_only:
            jobs += [(e, t) for e in open_eds for t in patterns.CORE]
        if not args.core_only:
            jobs += [(e, t) for e in largest for t in patterns.PROBES]
        for e, t in jobs:
            if (e[0], t.key) in done:
                continue
            try:
                res = search_count(client, e[2], e[0], t.search_phrase)
                hits, warn = res.totalhits, res.warning
            except RuntimeError as exc:
                hits, warn = None, f"error: {exc}"
            w.writerow([now_utc(), e[0], e[2], t.key, t.search_phrase, hits, warn])
            fh.flush()
            if hits:
                print(e[0], t.key, hits, flush=True)
    print("used (calls, bytes):", client.used())


if __name__ == "__main__":
    main()
