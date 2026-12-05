"""Namespaces of tagged pages that no longer exist, from the dumps' ``page`` tables.

    python scripts/s2_page_tables.py plan                    # which run per edition, sizes
    python scripts/s2_page_tables.py stream [--cap-gb 20]    # stream them, keep the ids needed

A page that the API reports missing existed in every snapshot that holds one of its tagged
links, so the ``page`` table of such a run lists it. For each edition the script picks the run
whose table covers the most of its missing ids, then (inside the byte cap) a second run for the
ids still uncovered. Each table is streamed once; only the wanted ids' namespace and title are
kept (no title in the user namespaces), written once to data/raw/pages_dump/<run>/<wiki>.parquet
with a manifest line.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from chattagcite import pagetable
from chattagcite.backfill import GB, append_manifest, read_manifest
from chattagcite.dumps import BASE
from chattagcite.http import Client, Limits, now_utc

RAW = Path("data/raw/backfill")
PAGES = Path("data/interim/pages")
OUT = Path("data/raw/pages_dump")
PLAN = Path("data/interim/s2/page_tables_plan.json")


def missing_ids() -> dict[str, set[int]]:
    out: dict[str, set[int]] = defaultdict(set)
    for f in sorted(PAGES.glob("*.jsonl")):
        latest = {}
        for e in read_manifest(f):
            latest[e["page_id"]] = e
        for pid, e in latest.items():
            if e["missing"]:
                out[e["wiki"]].add(pid)
    return out


def runs_of(missing: dict[str, set[int]]) -> dict[tuple[str, int], set[str]]:
    import pyarrow.parquet as pq

    out: dict[tuple[str, int], set[str]] = defaultdict(set)
    for manifest in sorted(RAW.glob("*/manifest.jsonl")):
        run = manifest.parent.name
        for e in read_manifest(manifest):
            wiki = e["wiki"]
            if e.get("status") != "ok" or wiki not in missing or not e.get("rows_tagged"):
                continue
            ids = pq.read_table(manifest.parent / f"{wiki}.parquet", columns=["page_id"])
            for pid in set(ids.column("page_id").to_pylist()) & missing[wiki]:
                out[(wiki, pid)].add(run)
    return out


def choose(missing: dict[str, set[int]], seen: dict[tuple[str, int], set[str]]) -> list[dict]:
    """Greedy: per edition the run covering most ids, then one more for the rest."""
    picks = []
    for wiki, ids in sorted(missing.items()):
        left = set(ids)
        for order in (1, 2):
            cover: dict[str, set[int]] = defaultdict(set)
            for pid in left:
                for run in seen.get((wiki, pid), ()):
                    cover[run].add(pid)
            if not cover:
                break
            run = max(cover, key=lambda r: (len(cover[r]), r))
            picks.append({"wiki": wiki, "run": run, "order": order, "ids": sorted(cover[run])})
            left -= cover[run]
            if not left:
                break
    return picks


def plan(client: Client) -> list[dict]:
    missing = missing_ids()
    picks = choose(missing, runs_of(missing))
    for p in picks:
        st = client.get_json(f"{BASE}/{p['wiki']}/{p['run']}/dumpstatus.json")
        job = (st or {}).get("jobs", {}).get("pagetable", {})
        name, info = next(iter(job.get("files", {}).items()), ("", {}))
        p.update(
            file=name,
            url=BASE + info.get("url", "") if info.get("url") else "",
            size=info.get("size"),
            sha1=info.get("sha1", ""),
            status=job.get("status", ""),
        )
    PLAN.parent.mkdir(parents=True, exist_ok=True)
    PLAN.write_text(json.dumps(picks, indent=1))
    first = [p for p in picks if p["order"] == 1]
    print(
        json.dumps(
            {
                "editions": len(missing),
                "missing_ids": sum(map(len, missing.values())),
                "covered_by_first_runs": sum(len(p["ids"]) for p in first),
                "covered_all": sum(len(p["ids"]) for p in picks),
                "first_runs_gb": round(sum(p["size"] or 0 for p in first) / GB, 2),
                "all_gb": round(sum(p["size"] or 0 for p in picks) / GB, 2),
            }
        )
    )
    return picks


def stream(client: Client, cap: int) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    picks = json.loads(PLAN.read_text())
    picks.sort(key=lambda p: (p["order"], p["size"] or 0))
    done = {(e["wiki"], e["run"]) for e in read_manifest(OUT / "manifest.jsonl") if e["ok"]}
    used = sum(int(e.get("bytes") or 0) for e in read_manifest(OUT / "manifest.jsonl"))
    for p in picks:
        if (p["wiki"], p["run"]) in done or not p["url"] or p["status"] != "done":
            continue
        if used + (p["size"] or 0) > cap:
            print(f"stop: {p['wiki']} {p['run']} would pass the cap", flush=True)
            break
        stats = pagetable.PageStats()
        with client.stream(p["url"], expected_size=p["size"]) as src:
            rows = list(pagetable.filter_ids(src, p["ids"], stats))
        used += stats.compressed_bytes
        ok = stats.sha1 == p["sha1"] and stats.compressed_bytes == p["size"]
        entry = {
            "wiki": p["wiki"],
            "run": p["run"],
            "file": p["file"],
            "sha1": stats.sha1,
            "ok": ok,
            "bytes": stats.compressed_bytes,
            "wanted": len(p["ids"]),
            "found": len(rows),
            "seconds": round(stats.seconds, 1),
            "finished": now_utc(),
        }
        if ok:
            dest = OUT / p["run"] / f"{p['wiki']}.parquet"
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                sys.exit(f"{dest} exists; raw files are written once")
            table = pa.Table.from_pylist(
                [{"page_id": r.page_id, "namespace": r.namespace, "title": r.title} for r in rows],
                schema=pa.schema(
                    [("page_id", pa.int64()), ("namespace", pa.int64()), ("title", pa.string())]
                ),
            )
            pq.write_table(table, dest, compression="zstd")
            dest.chmod(0o444)
        append_manifest(OUT / "manifest.jsonl", entry)
        print(json.dumps(entry), flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "stream"])
    ap.add_argument("--cap-gb", type=float, default=20.0)
    args = ap.parse_args()
    limits = Limits(
        max_calls=2000, max_bytes=int(args.cap_gb * GB), max_file_bytes=4 * GB, kinds=("dumps",)
    )
    client = Client("data/usage_log.csv", limits=limits, since=now_utc())
    if args.cmd == "plan":
        plan(client)
    else:
        stream(client, int(args.cap_gb * GB))
    return 0


if __name__ == "__main__":
    sys.exit(main())
