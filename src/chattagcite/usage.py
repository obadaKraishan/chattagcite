"""A daily summary of the usage log, which itself stays private.

    python -m chattagcite.usage [--log data/usage_log.csv] [--out data/usage_daily.csv]

The usage log (``data/usage_log.csv``) records every request with its path and query string,
and a query string can hold page ids of user pages, so the log is kept on the machine that made
the requests and never committed. The repository keeps this summary instead: per UTC day, host,
kind of request and HTTP status, the number of requests and the bytes received. No path and no
query string.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

FIELDS = ["date", "host", "kind", "status", "requests", "bytes"]


def summarize(log: Path) -> list[dict[str, str | int]]:
    """One row per (day, host, kind, status), sorted."""
    requests: Counter[tuple[str, str, str, str]] = Counter()
    nbytes: Counter[tuple[str, str, str, str]] = Counter()
    with log.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            key = (row["time"][:10], row["host"], row["kind"], row["status"])
            requests[key] += 1
            nbytes[key] += int(row["bytes"] or 0)
    return [
        {
            "date": d,
            "host": h,
            "kind": k,
            "status": s,
            "requests": requests[(d, h, k, s)],
            "bytes": nbytes[(d, h, k, s)],
        }
        for d, h, k, s in sorted(requests)
    ]


def write(rows: list[dict[str, str | int]], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--log", default="data/usage_log.csv")
    ap.add_argument("--out", default="data/usage_daily.csv")
    args = ap.parse_args(argv)
    rows = summarize(Path(args.log))
    write(rows, Path(args.out))
    total = sum(int(r["requests"]) for r in rows)
    print(f"{len(rows)} rows, {total} requests summarized to {args.out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
