"""Stream every retained ``externallinks`` run of every Wikipedia, keeping only tagged rows.

    python -m chattagcite.backfill plan    --index FILE --editions FILE --out PLAN.csv
    python -m chattagcite.backfill stream  --run 20260301 --wikis all|a,b,c --plan PLAN.csv
                                            --out DIR [--workers 2] [--max-gb 25]
    python -m chattagcite.backfill ingest  ARTIFACT_DIR --raw data/raw/backfill
    python -m chattagcite.backfill status  --plan PLAN.csv --raw data/raw/backfill

``plan`` lists each Wikipedia's run folders on dumps.wikimedia.org (one request per wiki) and
writes one line per (wiki, run) with a size estimate from ``index.json``. ``stream`` reads each
file's status from the run's ``dumpstatus.json``, streams the file once, decompresses and
filters it on the fly, checks its SHA-1 against the status, and writes the tagged rows to
``DIR/<run>/<wiki>.parquet`` (once, read-only) with a line in ``DIR/<run>/manifest.jsonl``. The
manifest is the progress file: a wiki already in it is skipped, so a stopped job can restart.
``stream`` exits 3 when a planned wiki is not done (the byte cap, a failed check, an error), so
the monthly job goes on with it the next night. Nothing else from the dump touches the disk.

The rows are facts only (ids, the URL, the tag); the page's namespace is not known while
streaming, so no title is ever read here.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
import time
import zlib
from collections.abc import Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from chattagcite import dumps, sqldump
from chattagcite.http import Client, Limits, exit_cleanly_on_term, now_utc

GB = 1_000_000_000
#: Passes over a run's missing wikis (a network error, a failed check) before stopping.
PASSES = 3
#: The columns of a raw backfill file.
RAW_COLUMNS = (
    "wiki",
    "run",
    "el_id",
    "page_id",
    "url",
    "host",
    "tags",
    "placement",
    "wrapper",
    "exact_case",
)


def where() -> str:
    """Where this process runs: ``actions`` on GitHub Actions, else ``mac``."""
    return "actions" if os.environ.get("GITHUB_ACTIONS") == "true" else "mac"


# -- the plan ------------------------------------------------------------------------------


def wikipedias(editions_csv: Path | str, index: dict[str, Any]) -> list[str]:
    """Every Wikipedia (open or closed) in the site-matrix list that ``index.json`` knows."""
    with Path(editions_csv).open(newline="", encoding="utf-8") as fh:
        names = {row["dbname"] for row in csv.DictReader(fh)}
    return sorted(n for n in names if n in index.get("wikis", {}))


PLAN_FIELDS = ["wiki", "run", "est_bytes"]


def read_plan(path: Path | str) -> list[dict[str, str]]:
    p = Path(path)
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def make_plan(client: Client, wikis: Iterable[str], index: dict[str, Any], out: Path) -> int:
    """Append each wiki's runs to ``out`` (skipping wikis already there); return new lines."""
    done = {row["wiki"] for row in read_plan(out)}
    latest = dumps.from_index(index)
    new = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    fresh = not out.exists()
    with out.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        if fresh:
            writer.writerow(PLAN_FIELDS)
        for wiki in wikis:
            if wiki in done:
                continue
            est = latest[wiki].size if wiki in latest and latest[wiki].size else 0
            for run in dumps.runs(client, wiki):
                writer.writerow([wiki, run, est])
                new += 1
            fh.flush()
    return new


# -- streaming one file -----------------------------------------------------------------------


def raw_rows(wiki: str, run: str, found: Iterable[tuple[sqldump.Row, list]]) -> list[dict]:
    """The rows written to a raw backfill file (no title, no namespace, no person)."""
    out = []
    for row, matches in found:
        url = row.url
        host = (urlsplit(url).hostname or "") if "//" in url else ""
        out.append(
            {
                "wiki": wiki,
                "run": run,
                "el_id": row.el_id,
                "page_id": row.page_id,
                "url": url,
                "host": host.lower(),
                "tags": "|".join(m.tag for m in matches),
                "placement": "|".join(m.placement for m in matches),
                "wrapper": "|".join(m.wrapper for m in matches),
                "exact_case": all(m.exact_case for m in matches),
            }
        )
    return out


def write_parquet_once(rows: list[dict], dest: Path) -> None:
    """Write the rows to ``dest`` once; the file is made read-only. If ``dest`` exists with the
    same rows it is kept as it is; with other rows it is an error."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    schema = pa.schema(
        [
            ("wiki", pa.string()),
            ("run", pa.string()),
            ("el_id", pa.int64()),
            ("page_id", pa.int64()),
            ("url", pa.string()),
            ("host", pa.string()),
            ("tags", pa.string()),
            ("placement", pa.string()),
            ("wrapper", pa.string()),
            ("exact_case", pa.bool_()),
        ]
    )
    table = pa.Table.from_pylist(rows, schema=schema)
    if dest.exists():
        # A job killed after writing the file and before its manifest line streams the file
        # again: the same rows keep the file as it is; other rows are an error.
        if pq.read_table(dest).equals(table):
            return
        raise FileExistsError(f"{dest} exists with other rows. Raw files are written once.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.unlink(missing_ok=True)
    pq.write_table(table, tmp, compression="zstd")
    tmp.rename(dest)
    dest.chmod(0o444)


@dataclass(frozen=True)
class Job:
    """One file to stream, and how."""

    wiki: str
    run: str
    out: str
    log: str
    since: str
    max_bytes: int
    min_interval: float
    lock: str | None = None


def append_manifest(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def read_manifest(path: Path) -> list[dict]:
    """The lines of a JSONL file. A last line cut short (a job killed while it wrote, so the
    file does not end with a newline) is left out; any other bad line is an error."""
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    lines = text.split("\n")
    out = []
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            if i == len(lines) - 1 and not text.endswith("\n"):
                break
            raise
    return out


def stream_one(job: Job, client: Client | None = None, tries: int = 2) -> dict:
    """Stream one wiki's file of one run; write its rows and a manifest line; return it."""
    if client is None:
        client = Client(
            job.log,
            lock_path=job.lock,
            limits=Limits(
                max_calls=100_000, max_bytes=job.max_bytes, max_file_bytes=8 * GB, kinds=("dumps",)
            ),
            since=job.since,
            min_interval=job.min_interval,
        )
    out = Path(job.out) / job.run
    entry: dict[str, Any] = {"wiki": job.wiki, "run": job.run, "where": where()}
    entry["started"] = now_utc()
    lf = dumps.run_status(client, job.wiki, job.run)
    if lf is None or not lf.url:
        entry.update(status="no_file", finished=now_utc())
        append_manifest(out / "manifest.jsonl", entry)
        return entry
    entry.update(
        file=lf.url.rsplit("/", 1)[-1],
        url=lf.url,
        size_status=lf.size,
        sha1_status=lf.sha1,
        job_status=lf.status,
        job_updated=lf.updated,
    )
    if lf.status != "done":
        entry.update(status="not_done", finished=now_utc())
        append_manifest(out / "manifest.jsonl", entry)
        return entry
    stats = sqldump.FilterStats()
    rows: list[dict] = []
    ok = False
    attempts = 0
    t0 = time.monotonic()
    for attempts in range(1, tries + 1):
        stats = sqldump.FilterStats()
        t0 = time.monotonic()
        try:
            with client.stream(lf.url, expected_size=lf.size) as src:
                rows = raw_rows(job.wiki, job.run, sqldump.filter_blocks(src, stats))
        except (OSError, EOFError, zlib.error) as exc:  # a network error or a cut stream
            if attempts == tries:
                raise
            print(f"{job.wiki} {job.run}: {type(exc).__name__}; trying again", flush=True)
            client.sleep(30)
            continue
        ok = (
            stats.sha1 == lf.sha1
            and stats.compressed_bytes == lf.size
            and list(stats.columns) == sqldump.EXPECTED_COLUMNS
        )
        if ok:
            break
    secs = time.monotonic() - t0
    entry.update(
        sha1=stats.sha1,
        sha1_ok=stats.sha1 == lf.sha1,
        bytes=stats.compressed_bytes,
        uncompressed_bytes=stats.uncompressed_bytes,
        columns=list(stats.columns),
        rows_total=stats.rows_total,
        rows_tagged=len(rows),
        fallbacks=stats.fallbacks,
        dump_completed=stats.dump_completed,
        seconds=round(secs, 2),
        mb_per_s=round(stats.compressed_bytes / 1e6 / secs, 2) if secs else None,
        attempts=attempts,
        finished=now_utc(),
    )
    if ok:
        write_parquet_once(rows, out / f"{job.wiki}.parquet")
        entry["status"] = "ok"
    else:
        entry["status"] = "check_failed"
    append_manifest(out / "manifest.jsonl", entry)
    return entry


def _run_job(job: Job) -> dict:
    """Entry point for a worker process."""
    try:
        return stream_one(job)
    except Exception as exc:  # the job goes on with the next file; the error is recorded
        entry = {
            "wiki": job.wiki,
            "run": job.run,
            "where": where(),
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}"[:300],
            "finished": now_utc(),
        }
        append_manifest(Path(job.out) / job.run / "manifest.jsonl", entry)
        return entry


def done_wikis(out: Path, run: str) -> set[str]:
    """Wikis of a run that need no more work: streamed and checked, or without a file."""
    return {
        e["wiki"]
        for e in read_manifest(out / run / "manifest.jsonl")
        if e.get("status") in ("ok", "no_file")
    }


def streamed_bytes(out: Path) -> int:
    """Bytes streamed in every attempt recorded under ``out`` (all runs)."""
    total = 0
    for manifest in sorted(out.glob("*/manifest.jsonl")):
        for e in read_manifest(manifest):
            total += int(e.get("bytes") or 0) * max(1, int(e.get("attempts") or 1))
    return total


def stream_run(
    run: str,
    wikis: list[str],
    out: Path,
    log: Path,
    workers: int,
    max_bytes: int,
    min_interval: float,
    estimates: dict[str, int] | None = None,
    lock: str | None = None,
) -> list[dict]:
    """Stream every wiki of one run with up to ``workers`` processes, biggest last."""
    todo = [w for w in wikis if w not in done_wikis(out, run)]
    since = now_utc()
    est = estimates or {}
    results: list[dict] = []
    budget_used = 0
    pending: dict[Future, int] = {}
    with ProcessPoolExecutor(max_workers=workers, initializer=exit_cleanly_on_term) as pool:
        queue = list(todo)
        while queue or pending:
            while queue and len(pending) < workers:
                wiki = queue[0]
                size = est.get(wiki, 0)
                in_flight = sum(pending.values())
                if budget_used + in_flight + size > max_bytes:
                    print(f"stop: {wiki} would pass the byte cap of {max_bytes:,}", flush=True)
                    queue.clear()
                    break
                queue.pop(0)
                job = Job(wiki, run, str(out), str(log), since, max_bytes, min_interval, lock)
                pending[pool.submit(_run_job, job)] = size
            if not pending:
                break
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for fut in finished:
                pending.pop(fut)
                entry = fut.result()
                budget_used += int(entry.get("bytes") or 0) * max(
                    1, int(entry.get("attempts") or 1)
                )
                results.append(entry)
                print(json.dumps(_brief(entry)), flush=True)
    return results


def stream_all(
    plan: list[dict[str, str]],
    out: Path,
    log: Path,
    workers: int,
    cap_bytes: int,
    min_interval: float,
    runs: list[str] | None = None,
) -> int:
    """Stream every planned run, oldest first, within ``cap_bytes`` for all runs together.

    The bytes already streamed are read back from the manifests under ``out`` (every attempt
    counts), so a restarted job keeps to the same cap. Returns the runs finished.
    """
    by_run: dict[str, dict[str, int]] = {}
    for row in plan:
        by_run.setdefault(row["run"], {})[row["wiki"]] = int(row["est_bytes"] or 0)
    finished = 0
    for run in sorted(by_run):
        if runs and run not in runs:
            continue
        est = by_run[run]
        wikis = sorted(est, key=lambda w: (est[w], w))
        for attempt in range(1, PASSES + 1):
            left = cap_bytes - streamed_bytes(out)
            todo = set(wikis) - done_wikis(out, run)
            if not todo:
                break
            print(
                f"run {run}, pass {attempt}: {len(todo)} wikis, {left / GB:.1f} GB left in the cap",
                flush=True,
            )
            stream_run(run, wikis, out, log, workers, left, min_interval, est)
        if done_wikis(out, run) >= set(wikis):
            finished += 1
        else:
            print(f"run {run} is not complete; stopping here", flush=True)
            break
    return finished


def _brief(e: dict) -> dict:
    keys = ("wiki", "run", "status", "bytes", "rows_total", "rows_tagged", "mb_per_s", "error")
    return {k: e[k] for k in keys if k in e}


# -- ingest and status ------------------------------------------------------------------------


def ingest(artifact: Path, raw: Path) -> dict[str, int]:
    """Copy streamed runs from an artifact folder into the raw store, write-once."""
    counts = {"copied": 0, "same": 0, "manifest_lines": 0}
    for manifest in sorted(artifact.rglob("manifest.jsonl")):
        run = manifest.parent.name
        dest_dir = raw / run
        for pq_file in sorted(manifest.parent.glob("*.parquet")):
            dest = dest_dir / pq_file.name
            if dest.exists():
                if dest.read_bytes() != pq_file.read_bytes():
                    raise FileExistsError(f"{dest} exists with other contents.")
                counts["same"] += 1
                continue
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(pq_file, dest)
            dest.chmod(0o444)
            counts["copied"] += 1
        have = {json.dumps(e, sort_keys=True) for e in read_manifest(dest_dir / "manifest.jsonl")}
        for e in read_manifest(manifest):
            line = json.dumps(e, sort_keys=True)
            if line not in have:
                append_manifest(dest_dir / "manifest.jsonl", e)
                counts["manifest_lines"] += 1
    return counts


def status(plan: list[dict[str, str]], raw: Path) -> dict[str, Any]:
    """Planned and done files and bytes, per run."""
    per_run: dict[str, dict[str, int]] = {}
    for row in plan:
        r = per_run.setdefault(row["run"], {"planned": 0, "est_bytes": 0, "ok": 0, "bytes": 0})
        r["planned"] += 1
        r["est_bytes"] += int(row["est_bytes"] or 0)
    for run, r in per_run.items():
        for e in read_manifest(raw / run / "manifest.jsonl"):
            if e.get("status") == "ok":
                r["ok"] += 1
                r["bytes"] += int(e.get("bytes") or 0)
    return {"runs": dict(sorted(per_run.items())), "streamed_bytes": streamed_bytes(raw)}


# -- command line -----------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--index", required=True)
    p.add_argument("--editions", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--log", default="data/usage_log.csv")
    p.add_argument("--per-minute", type=float, default=0)
    s = sub.add_parser("stream")
    s.add_argument("--run", required=True)
    s.add_argument("--wikis", required=True, help="all (from --plan), or names joined by commas")
    s.add_argument("--plan")
    s.add_argument("--out", required=True)
    s.add_argument("--log", default="data/usage_log.csv")
    s.add_argument("--workers", type=int, default=1)
    s.add_argument("--max-gb", type=float, default=25.0)
    s.add_argument("--per-minute", type=float, default=0)
    i = sub.add_parser("ingest")
    i.add_argument("artifact")
    i.add_argument("--raw", default="data/raw/backfill")
    a = sub.add_parser("all")
    a.add_argument("--plan", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--log", default="data/usage_log.csv")
    a.add_argument("--workers", type=int, default=2)
    a.add_argument("--cap-gb", type=float, required=True)
    a.add_argument("--per-minute", type=float, default=0)
    a.add_argument("--runs", default="", help="only these runs, joined by commas")
    t = sub.add_parser("status")
    t.add_argument("--plan", required=True)
    t.add_argument("--raw", default="data/raw/backfill")
    args = ap.parse_args(argv)
    exit_cleanly_on_term()

    if args.cmd == "plan":
        index = json.loads(Path(args.index).read_text(encoding="utf-8"))
        interval = 60.0 / args.per_minute if args.per_minute else 0.35
        client = Client(
            args.log,
            min_interval=interval,
            limits=Limits(max_calls=1000, kinds=("dumps",), max_bytes=10**12),
            since=now_utc(),
        )
        new = make_plan(client, wikipedias(args.editions, index), index, Path(args.out))
        print(f"{new} lines added to {args.out}")
    elif args.cmd == "stream":
        if args.workers > 2:
            ap.error("at most two connections to dumps.wikimedia.org")
        plan = [r for r in read_plan(args.plan) if r["run"] == args.run] if args.plan else []
        if args.wikis == "all":
            if not plan:
                ap.error("--wikis all needs a --plan with this run")
            wikis = [r["wiki"] for r in plan]
        else:
            wikis = [w for w in args.wikis.split(",") if w]
        est = {r["wiki"]: int(r["est_bytes"] or 0) for r in plan}
        # Small files first and the biggest last: an early stop loses the least.
        wikis.sort(key=lambda w: (est.get(w, 0), w))
        interval = 60.0 / args.per_minute if args.per_minute else 0.35
        stream_run(
            args.run,
            wikis,
            Path(args.out),
            Path(args.log),
            args.workers,
            int(args.max_gb * GB),
            interval,
            est,
        )
        left = sorted(set(wikis) - done_wikis(Path(args.out), args.run))
        if left:
            # a cap, a failed check or an error: the step is not done, and the next night
            # goes on with these wikis
            print(json.dumps({"run": args.run, "not_done": len(left), "first": left[:10]}))
            return 3
    elif args.cmd == "all":
        if args.workers > 2:
            ap.error("at most two connections to dumps.wikimedia.org")
        interval = 60.0 / args.per_minute if args.per_minute else 0.35
        stream_all(
            read_plan(args.plan),
            Path(args.out),
            Path(args.log),
            args.workers,
            int(args.cap_gb * GB),
            interval,
            [r for r in args.runs.split(",") if r] or None,
        )
    elif args.cmd == "ingest":
        print(json.dumps(ingest(Path(args.artifact), Path(args.raw))))
    else:
        print(json.dumps(status(read_plan(args.plan), Path(args.raw)), indent=1))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
