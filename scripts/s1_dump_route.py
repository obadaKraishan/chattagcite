"""The dump route, measured on small editions.

    python scripts/s1_dump_route.py download WIKI RUN     # the file to data/raw/dumps/WIKI/RUN/
    python scripts/s1_dump_route.py filter WIKI RUN       # parse the local file, keep tagged rows
    python scripts/s1_dump_route.py stream WIKI RUN       # download+decompress+filter, no file kept
    python scripts/s1_dump_route.py titles WIKI RUN       # page ids -> titles and namespaces

Tagged rows go to data/interim/s1/links/WIKI-RUN.csv (facts only: ids, URL, tag); timings and
counts to data/interim/s1/dump_route.jsonl.
"""

from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from chattagcite import sqldump
from chattagcite.dumps import run_status
from chattagcite.http import default_client, now_utc

RAW = Path("data/raw/dumps")
USER_NAMESPACES = {2, 3}
OUT = Path("data/interim/s1")
FIELDS = [
    "dbname",
    "run",
    "el_id",
    "page_id",
    "url",
    "domain",
    "tags",
    "placement",
    "wrapper",
    "exact_case",
]


def local_path(wiki: str, run: str) -> Path:
    return RAW / wiki / run / f"{wiki}-{run}-externallinks.sql.gz"


def record(entry: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    entry["time"] = now_utc()
    with (OUT / "dump_route.jsonl").open("a") as fh:
        fh.write(json.dumps(entry) + "\n")
    print(json.dumps(entry))


def write_rows(wiki: str, run: str, found) -> int:
    out = OUT / "links" / f"{wiki}-{run}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(FIELDS)
        for row, ms in found:
            url = row.url
            host = (urlsplit(url).hostname or "") if "://" in url else ""
            w.writerow(
                [
                    wiki,
                    run,
                    row.el_id,
                    row.page_id,
                    url,
                    host,
                    "|".join(m.tag for m in ms),
                    "|".join(m.placement for m in ms),
                    "|".join(m.wrapper for m in ms),
                    all(m.exact_case for m in ms),
                ]
            )
            n += 1
    return n


def download(wiki: str, run: str) -> None:
    client = default_client()
    lf = run_status(client, wiki, run)
    if lf is None or lf.status != "done" or not lf.size:
        sys.exit(f"{wiki} {run}: no finished externallinks file ({lf})")
    t0 = time.monotonic()
    n = client.download(lf.url, local_path(wiki, run), expected_size=lf.size)
    secs = time.monotonic() - t0
    record(
        {
            "step": "download",
            "wiki": wiki,
            "run": run,
            "bytes": n,
            "expected": lf.size,
            "sha1": lf.sha1,
            "seconds": round(secs, 2),
            "mb_per_s": round(n / 1e6 / secs, 2),
        }
    )


def filter_local(wiki: str, run: str) -> None:
    stats = sqldump.FilterStats()
    path = local_path(wiki, run)
    with path.open("rb") as fh:
        n = write_rows(wiki, run, sqldump.filter_gzip(fh, stats))
    record(
        {
            "step": "filter_local",
            "wiki": wiki,
            "run": run,
            "matched": n,
            "rows_total": stats.rows_total,
            "insert_lines": stats.insert_lines,
            "candidate_lines": stats.candidate_lines,
            "columns": stats.columns,
            "compressed_bytes": path.stat().st_size,
            "uncompressed_bytes": stats.uncompressed_bytes,
            "seconds": round(stats.seconds, 2),
            "compressed_mb_per_s": round(path.stat().st_size / 1e6 / stats.seconds, 2),
        }
    )


def stream(wiki: str, run: str) -> None:
    client = default_client()
    lf = run_status(client, wiki, run)
    if lf is None or not lf.size:
        sys.exit("no file")
    stats = sqldump.FilterStats()
    t0 = time.monotonic()
    with client.stream(lf.url, expected_size=lf.size) as src:
        found = list(sqldump.filter_gzip(src, stats))
        got = src.total
    secs = time.monotonic() - t0
    record(
        {
            "step": "stream_filter",
            "wiki": wiki,
            "run": run,
            "matched": len(found),
            "rows_total": stats.rows_total,
            "compressed_bytes": got,
            "uncompressed_bytes": stats.uncompressed_bytes,
            "seconds": round(secs, 2),
            "compressed_mb_per_s": round(got / 1e6 / secs, 2),
        }
    )


def titles(wiki: str, run: str) -> None:
    client = default_client()
    # RUN may be several runs joined by commas: their page ids are looked up together.
    ids_set: set[int] = set()
    for one in run.split(","):
        with (OUT / "links" / f"{wiki}-{one}.csv").open() as fh:
            ids_set |= {int(r["page_id"]) for r in csv.DictReader(fh)}
    ids = sorted(ids_set)
    run = run.replace(",", "+")
    host = f"{wiki.removesuffix('wiki').replace('_', '-')}.wikipedia.org"
    out = OUT / "links" / f"{wiki}-{run}-pages.csv"
    calls = 0
    with out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["dbname", "page_id", "ns", "title", "missing"])
        for i in range(0, len(ids), 50):
            chunk = ids[i : i + 50]
            data = client.action(host, {"pageids": "|".join(map(str, chunk))})
            calls += 1
            for p in data["query"]["pages"]:
                # A user page's title is a user name: never kept (namespaces 2 and 3).
                title = "" if p.get("ns") in USER_NAMESPACES else p.get("title", "")
                w.writerow(
                    [wiki, p["pageid"], p.get("ns", ""), title, bool(p.get("missing", False))]
                )
    record({"step": "titles", "wiki": wiki, "run": run, "pages": len(ids), "calls": calls})


if __name__ == "__main__":
    cmd, wiki, run = sys.argv[1:4]
    {"download": download, "filter": filter_local, "stream": stream, "titles": titles}[cmd](
        wiki, run
    )
