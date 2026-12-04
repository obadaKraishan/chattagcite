"""Collect the session's aggregate results for the report (no per-link rows).

    python scripts/s2_collect.py --since ISO-TIME

Writes to data/interim/s2/results/: backfill_runs.csv (per run: files, bytes, rows, tagged rows,
checks, minutes), backfill_summary.json, usage_summary.json (requests and bytes by kind since the
session's start, and the busiest minute of API calls), filter1346_summary.json and
filter1346_gap.json.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from chattagcite.backfill import read_manifest

OUT = Path("data/interim/s2/results")
RAW = Path("data/raw/backfill")


def ts(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ").timestamp()


def backfill() -> dict:
    rows = []
    for m in sorted(RAW.glob("*/manifest.jsonl")):
        es = read_manifest(m)
        latest = {}
        for e in es:
            latest[e["wiki"]] = e
        ok = [e for e in latest.values() if e.get("status") == "ok"]
        started = [ts(e["started"]) for e in es if e.get("started")]
        finished = [ts(e["finished"]) for e in es if e.get("finished")]
        rows.append(
            {
                "run": m.parent.name,
                "files_ok": len(ok),
                "files_other": dict(
                    Counter(e["status"] for e in latest.values() if e["status"] != "ok")
                ),
                "attempts": len(es),
                "gb": round(sum(e["bytes"] for e in ok) / 1e9, 3),
                "rows_total": sum(e["rows_total"] for e in ok),
                "rows_tagged": sum(e["rows_tagged"] for e in ok),
                "editions_with_tagged": sum(1 for e in ok if e["rows_tagged"]),
                "sha1_all_ok": all(e["sha1_ok"] for e in ok),
                "streamed_on": dict(Counter(e["where"] for e in ok)),
                "first_start": min(e["started"] for e in es if e.get("started")) if started else "",
                "last_finish": max(e["finished"] for e in es if e.get("finished"))
                if finished
                else "",
                "dump_completed_range": [
                    min((e["dump_completed"] for e in ok if e.get("dump_completed")), default=""),
                    max((e["dump_completed"] for e in ok if e.get("dump_completed")), default=""),
                ],
            }
        )
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "backfill_runs.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    all_attempts = [
        e for m in RAW.glob("*/manifest.jsonl") for e in read_manifest(m) if e.get("bytes")
    ]
    summary = {
        "runs": len(rows),
        "files_ok": sum(r["files_ok"] for r in rows),
        "gb_in_ok_files": round(sum(r["gb"] for r in rows), 2),
        "gb_streamed_all_attempts": round(
            sum(e["bytes"] * max(1, e.get("attempts", 1)) for e in all_attempts) / 1e9, 2
        ),
        "rows_total": sum(r["rows_total"] for r in rows),
        "rows_tagged": sum(r["rows_tagged"] for r in rows),
        "big_files_mb_per_s": sorted(
            e["mb_per_s"] for e in all_attempts if e.get("bytes", 0) > 300e6 and e.get("mb_per_s")
        ),
    }
    (OUT / "backfill_summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1)[:1500])
    return summary


def usage(since: str) -> dict:
    with Path("data/usage_log.csv").open(newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["time"] >= since]
    by_kind = Counter(r["kind"] for r in rows)
    bytes_kind: Counter = Counter()
    for r in rows:
        bytes_kind[r["kind"]] += int(r["bytes"] or 0)
    per_min: Counter = Counter(r["time"][:16] for r in rows if r["kind"] == "action")
    hosts = Counter(r["host"] for r in rows if r["kind"] == "action")
    status = Counter(r["status"] for r in rows)
    out = {
        "since": since,
        "requests": len(rows),
        "by_kind": dict(by_kind),
        "bytes_by_kind": dict(bytes_kind),
        "gb_all": round(sum(bytes_kind.values()) / 1e9, 2),
        "action_calls": by_kind["action"],
        "action_busiest_minute": per_min.most_common(1),
        "action_minutes_over_60": sum(1 for v in per_min.values() if v > 60),
        "action_hosts": dict(hosts.most_common(10)),
        "status": dict(status),
    }
    (OUT / "usage_summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    return out


def filter1346() -> None:
    for cmd, name in (
        ("summary", "filter1346_summary.json"),
        ("gap-summary", "filter1346_gap.json"),
    ):
        res = subprocess.run(
            [sys.executable, "scripts/s2_filter1346.py", cmd],
            capture_output=True,
            text=True,
            check=True,
        )
        (OUT / name).write_text(res.stdout)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True)
    args = ap.parse_args()
    backfill()
    usage(args.since)
    filter1346()
    return 0


if __name__ == "__main__":
    sys.exit(main())
