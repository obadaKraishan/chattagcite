"""Page ids to their current namespace and title, 50 ids a call, as a resumable batch.

    python -m chattagcite.pages --raw data/raw/backfill --editions FILE --out data/interim/pages
        --since ISO-TIME [--per-minute 60] [--max-action-calls N]

For every edition, the page ids of its tagged rows (all runs) are looked up with one
``action=query&pageids=...&prop=info`` call per 50 ids. One line per page id goes to
``<out>/<wiki>.jsonl``: the id, its namespace, its title (empty in namespaces 2 and 3, whose
title is a username), whether it is a redirect, and whether it is missing now (then the
namespace is unknown). Ids already in the file are skipped, so the job can restart.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

from chattagcite.backfill import append_manifest, read_manifest
from chattagcite.http import Client, Limits, exit_cleanly_on_term, now_utc

USER_NAMESPACES = frozenset({2, 3})
PER_CALL = 50


def hosts(editions_csv: Path | str) -> dict[str, str]:
    """dbname -> host, from the site matrix list."""
    with Path(editions_csv).open(newline="", encoding="utf-8") as fh:
        return {row["dbname"]: row["host"] for row in csv.DictReader(fh)}


def tagged_page_ids(raw: Path) -> dict[str, set[int]]:
    """Every page id with a tagged row in any checked raw file, by edition."""
    import pyarrow.parquet as pq

    out: dict[str, set[int]] = {}
    for manifest in sorted(raw.glob("*/manifest.jsonl")):
        for e in read_manifest(manifest):
            if e.get("status") != "ok" or not e.get("rows_tagged"):
                continue
            path = manifest.parent / f"{e['wiki']}.parquet"
            ids = pq.read_table(path, columns=["page_id"]).column("page_id").to_pylist()
            out.setdefault(e["wiki"], set()).update(ids)
    return out


def parse(wiki: str, data: dict[str, Any], asked: list[int]) -> list[dict[str, Any]]:
    """One line per asked id from a ``pageids`` answer; nothing else is kept."""
    out = []
    seen = set()
    for p in data.get("query", {}).get("pages", []):
        pid = p.get("pageid")
        if pid is None:
            continue
        seen.add(pid)
        missing = bool(p.get("missing"))
        ns = None if missing else p.get("ns")
        title = "" if missing or ns in USER_NAMESPACES else p.get("title", "")
        out.append(
            {
                "wiki": wiki,
                "page_id": pid,
                "ns": ns,
                "title": title,
                "redirect": bool(p.get("redirect")),
                "missing": missing,
            }
        )
    for pid in asked:
        if pid not in seen:  # not answered at all: treat as missing
            out.append(
                {
                    "wiki": wiki,
                    "page_id": pid,
                    "ns": None,
                    "title": "",
                    "redirect": False,
                    "missing": True,
                }
            )
    return out


def lookup(client: Client, wiki: str, host: str, ids: list[int], out: Path) -> int:
    """Look up ``ids`` not yet in ``out/<wiki>.jsonl``; return the calls made."""
    path = out / f"{wiki}.jsonl"
    done = {e["page_id"] for e in read_manifest(path)}
    todo = sorted(set(ids) - done)
    calls = 0
    for i in range(0, len(todo), PER_CALL):
        chunk = todo[i : i + PER_CALL]
        data = client.action(host, {"pageids": "|".join(map(str, chunk)), "prop": "info"})
        calls += 1
        for line in parse(wiki, data, chunk):
            append_manifest(path, {**line, "checked": now_utc()})
    return calls


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", default="data/raw/backfill")
    ap.add_argument("--editions", default="data/interim/s1/editions.csv")
    ap.add_argument("--out", default="data/interim/pages")
    ap.add_argument("--log", default="data/usage_log.csv")
    ap.add_argument("--since", required=True, help="the session's start, to count its calls")
    ap.add_argument("--per-minute", type=float, default=60)
    ap.add_argument("--max-action-calls", type=int, default=40_000)
    args = ap.parse_args(argv)
    exit_cleanly_on_term()
    client = Client(
        args.log,
        limits=Limits(max_calls=args.max_action_calls, kinds=("action",)),
        since=args.since,
        min_interval=60.0 / args.per_minute,
        respect_quiet=True,
    )
    where = hosts(args.editions)
    ids = tagged_page_ids(Path(args.raw))
    total = 0
    for wiki in sorted(ids):
        total += lookup(client, wiki, where[wiki], sorted(ids[wiki]), Path(args.out))
    print(
        json.dumps({"editions": len(ids), "page_ids": sum(map(len, ids.values())), "calls": total})
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
