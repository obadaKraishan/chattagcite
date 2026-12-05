"""Daily page views of every article that holds (or held) a tagged link, as a resumable batch.

    python scripts/s3_pageviews.py plan [--end YYYYMMDD]
    python scripts/s3_pageviews.py run [--max N]
    python scripts/s3_pageviews.py status

One Analytics API call per article (``user`` agent, all access, daily), from the earliest day
any of its tagged links is known to be present (the adding revision's day when the history
found it, otherwise the first snapshot that holds the link) to the last full day before the
plan was made. Calls are at least 1.05 s apart and go through the shared lock; the batch sleeps
through the Monday window and stops at the session's budget of Analytics calls. The views are
CC0 (Wikimedia's Analytics API).

Wikimedia reclassified traffic with a new bot detection (KAPOW): from 20 June 2026 the public
daily views count less traffic as human than before that day, so views before and after it are
not comparable.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from chattagcite.http import BudgetExceeded, Client, Limits, SourceBlocked, now_utc
from chattagcite.tables import read, read_history

TABLES = Path("data/interim/tables")
HISTORY = Path("data/interim/history/results.jsonl")
OUT = Path("data/interim/pageviews")
PLAN = OUT / "plan.jsonl"
SERIES = OUT / "series.jsonl"
SINCE = "2026-12-05T13:00:00Z"
BUDGET = 17_000
API = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"


def plan(end: str = "") -> dict:
    links = [r for r in read(TABLES / "links.parquet") if r["namespace"] == 0]
    hist = read_history(HISTORY)
    hosts = {}
    import csv

    with Path("data/interim/s1/editions.csv").open(newline="", encoding="utf-8") as fh:
        hosts = {r["dbname"]: r["host"] for r in csv.DictReader(fh)}
    last = end or (date.today() - timedelta(days=1)).strftime("%Y%m%d")
    pages: dict[tuple[str, int], dict] = {}
    for r in links:
        if not r["page_exists"]:
            continue
        h = hist.get(r["link_id"], {})
        start = h.get("added_at", "")[:10].replace("-", "") or r["first_seen"].strftime("%Y%m%d")
        key = (r["wiki"], r["page_id"])
        cur = pages.get(key)
        if cur is None:
            pages[key] = {
                "wiki": r["wiki"],
                "project": hosts[r["wiki"]].removesuffix(".org"),
                "page_id": r["page_id"],
                "title": r["title"],
                "start": start,
                "end": last,
            }
        else:
            cur["start"] = min(cur["start"], start)
    out = sorted(pages.values(), key=lambda p: (p["wiki"], p["page_id"]))
    OUT.mkdir(parents=True, exist_ok=True)
    with PLAN.open("w", encoding="utf-8") as fh:
        for p in out:
            fh.write(json.dumps(p, ensure_ascii=False, sort_keys=True) + "\n")
    summary = {
        "articles": len(out),
        "editions": len({p["wiki"] for p in out}),
        "end": last,
        "earliest_start": min(p["start"] for p in out),
        "links_with_dated_start": sum(
            1 for r in links if hist.get(r["link_id"], {}).get("added_at")
        ),
    }
    (OUT / "plan_summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def url(p: dict) -> str:
    article = quote(p["title"].replace(" ", "_"), safe="")
    return f"{API}/{p['project']}/all-access/user/{article}/daily/{p['start']}00/{p['end']}00"


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        return [json.loads(x) for x in fh if x.strip()]


def run(max_n: int = 0) -> None:
    jobs = read_jsonl(PLAN)
    done = {(e["wiki"], e["page_id"]) for e in read_jsonl(SERIES)}
    client = Client(
        "data/usage_log.csv",
        limits=Limits(max_calls=BUDGET, max_bytes=10**12, kinds=("analytics",)),
        since=SINCE,
        respect_quiet=True,
    )
    n = 0
    for p in jobs:
        if (p["wiki"], p["page_id"]) in done:
            continue
        if max_n and n >= max_n:
            break
        line = {k: p[k] for k in ("wiki", "page_id", "start", "end")}
        try:
            data = client.get_json(url(p))
        except BudgetExceeded as exc:
            print(f"Stopped: {exc}", flush=True)
            break
        except SourceBlocked as exc:
            print(f"Stopped: {exc}", flush=True)
            break
        except RuntimeError as exc:
            line.update(status="error", error=str(exc)[:200])
            data = None
        if "status" not in line:
            if data is None:
                line.update(status="no_data", views={})
            else:
                items = data.get("items", [])
                line.update(
                    status="ok",
                    views={i["timestamp"][:8]: int(i["views"]) for i in items},
                )
        line["at"] = now_utc()
        with SERIES.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, sort_keys=True) + "\n")
        n += 1
        if n % 200 == 0 or max_n:
            print(
                f"{now_utc()} articles {n} (+{len(done)} before) {p['wiki']} {line['status']}",
                flush=True,
            )


def status() -> dict:
    lines = read_jsonl(SERIES)
    return {
        "articles_done": len(lines),
        "articles_left": len(read_jsonl(PLAN)) - len({(e["wiki"], e["page_id"]) for e in lines}),
        "status": dict(Counter(e["status"] for e in lines)),
        "views_total": sum(sum(e.get("views", {}).values()) for e in lines),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--end", default="")
    r = sub.add_parser("run")
    r.add_argument("--max", type=int, default=0)
    sub.add_parser("status")
    args = ap.parse_args()
    if args.cmd == "plan":
        print(json.dumps(plan(args.end), indent=1))
    elif args.cmd == "run":
        run(args.max)
    else:
        print(json.dumps(status(), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
