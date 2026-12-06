"""The history of every tagged article link, as a resumable batch job.

    python scripts/s3_history.py plan
    python scripts/s3_history.py run [--sample N --out FILE] [--max-pages N]
    python scripts/s3_history.py status

``plan`` turns the final tables into one job per article (namespace 0): for each tagged link,
the window of its adding revision and, when it is gone, of its removing revision; and for each
English link that edit filter 1346 saw being added and no snapshot holds, its removal. A link
whose adding revision the filter route already knows (same page and URL, inside the window)
starts from that revision.

``run`` works through the jobs in order (pages with new or gone links first, then the English
filter-route removals, then the links of the first snapshot) and appends one line per page to
the results file, which is also the progress file: a stopped run resumes at the next page (it
exits 3 when the budget stopped it, 4 when the source did, 5 after 20 errors in a row). Every
request goes through the shared lock (0.35 s between any two, ``maxlag=5``), sleeps through the
Monday window, and counts against the session's budget of Action API calls. Page text is read in
memory and never written; no request here asks for a user, and the only edit summaries asked for
are removing revisions', read in memory for a yes or no (``linkhistory.Summaries``).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from chattagcite import linkhistory, models
from chattagcite.backfill import read_manifest
from chattagcite.http import (
    ApiError,
    BudgetExceeded,
    Client,
    Limits,
    SourceBlocked,
    exit_cleanly_on_term,
    now_utc,
)
from chattagcite.tables import read

TABLES = Path("data/interim/tables")
OUT = Path("data/interim/history")
PLAN = OUT / "plan.jsonl"
RESULTS = OUT / "results.jsonl"
EDITIONS = Path("data/interim/s1/editions.csv")
LOG = Path("data/usage_log.csv")
#: The editions' undo and rollback summary phrases (from their interface messages).
PHRASES = Path("data/interim/siteinfo/revert_messages.json")
#: The batch's start: its Action API budget counts from here (the monthly job passes its own).
SINCE = os.environ.get("CHATTAGCITE_SINCE", "2026-12-05T13:00:00Z")
BUDGET = int(os.environ.get("CHATTAGCITE_BUDGET", "150000"))


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def day(d: date) -> str:
    return f"{d.isoformat()}T00:00:00Z"


def hosts() -> dict[str, str]:
    with EDITIONS.open(newline="", encoding="utf-8") as fh:
        return {r["dbname"]: r["host"] for r in csv.DictReader(fh)}


def plan() -> dict:
    links = [r for r in read(TABLES / "links.parquet") if r["namespace"] == 0]
    snaps = read(TABLES / "snapshots.parquet")
    adds = read(TABLES / "enwiki_filter_additions.parquet")
    host = hosts()
    runs: dict[str, list[date]] = defaultdict(list)
    done_at: dict[tuple[str, date], str] = {}
    for s in snaps:
        runs[s["wiki"]].append(s["snapshot"])
        done_at[(s["wiki"], s["snapshot"])] = iso(s["dump_completed_at"])
    for v in runs.values():
        v.sort()
    filt: dict[tuple[int, str], list[tuple[str, int]]] = defaultdict(list)
    for a in adds:
        if a["namespace"] == 0 and a["rev_id"] is not None:
            filt[(a["page_id"], a["url"])].append((iso(a["timestamp"]), a["rev_id"]))
    jobs: dict[tuple[str, int], dict] = {}
    kinds: Counter = Counter()

    def job(wiki: str, page_id: int, exists: bool = True) -> dict:
        key = (wiki, page_id)
        if key not in jobs:
            jobs[key] = {
                "wiki": wiki,
                "host": host[wiki],
                "page_id": page_id,
                "exists": exists,
                "tasks": [],
                "kinds": [],
            }
        return jobs[key]

    for r in links:
        wiki, rs = r["wiki"], runs[r["wiki"]]
        i = rs.index(r["first_seen"])
        add_end = done_at[(wiki, r["first_seen"])]
        add_start = linkhistory.EARLIEST if r["survived_to_first_snapshot"] else day(rs[i - 1])
        task = {"key": r["link_id"], "url": r["url"], "add_start": add_start, "add_end": add_end}
        kind = "first_snapshot" if r["survived_to_first_snapshot"] else "new"
        if r["status"] == "gone":
            j = rs.index(r["last_seen"])
            task.update(gone=True, remove_end=done_at[(wiki, rs[j + 1])])
            kind += "+gone"
        if wiki == "enwiki":
            seen = [
                x for x in filt.get((r["page_id"], r["url"]), []) if add_start <= x[0] <= add_end
            ]
            if seen:
                when, rev = max(seen)
                task.update(known_add_rev=rev, add_start=when)
                kind += "+filter_route_add"
        kinds[kind] += 1
        jb = job(wiki, r["page_id"], r["page_exists"])
        jb["tasks"].append(task)
        jb["kinds"].append(kind)
    # English filter-route links that no snapshot holds: their removal
    en = {(r["page_id"], r["url"]) for r in links if r["wiki"] == "enwiki"}
    en_done = sorted(done_at[("enwiki", s)] for s in runs["enwiki"])
    for a in adds:
        if a["namespace"] != 0 or (a["page_id"], a["url"]) in en:
            continue
        when = iso(a["timestamp"])
        later = [c for c in en_done if c > when]
        if not later:
            kinds["filter_after_last_dump"] += 1
            continue
        jb = job("enwiki", a["page_id"])
        jb["tasks"].append(
            {
                "key": "f" + models.link_id("enwiki", a["rev_id"], a["url"])[1:],
                "url": a["url"],
                "add_start": when,
                "add_end": when,
                "gone": True,
                "remove_end": later[0],
                "known_add_rev": a["rev_id"],
            }
        )
        jb["kinds"].append("filter_never_in_snapshot")
        kinds["filter_never_in_snapshot"] += 1
    out = []
    for jb in jobs.values():
        ks = jb.pop("kinds")
        if any(("new" in k or "gone" in k) for k in ks):
            jb["priority"] = 0
        elif any(k == "filter_never_in_snapshot" for k in ks):
            jb["priority"] = 1
        else:
            jb["priority"] = 2
        jb["tasks"] = _dedupe(jb["tasks"])
        out.append(jb)
    out.sort(key=lambda j: (j["priority"], j["wiki"], j["page_id"]))
    OUT.mkdir(parents=True, exist_ok=True)
    with PLAN.open("w", encoding="utf-8") as fh:
        for jb in out:
            fh.write(json.dumps(jb, sort_keys=True) + "\n")
    summary = {
        "pages": len(out),
        "pages_by_priority": dict(Counter(j["priority"] for j in out)),
        "pages_missing": sum(not j["exists"] for j in out),
        "tasks": sum(len(j["tasks"]) for j in out),
        "tasks_by_kind": dict(sorted(kinds.items())),
        "editions": len({j["wiki"] for j in out}),
    }
    (OUT / "plan_summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def _dedupe(tasks: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out = []
    for t in tasks:
        if t["key"] not in seen:
            seen.add(t["key"])
            out.append(t)
    return out


def read_jsonl(path: Path) -> list[dict]:
    """A JSONL file's lines (a last line cut short by a kill is left out)."""
    return read_manifest(path)


def run(
    sample: int = 0,
    out: Path = RESULTS,
    max_pages: int = 0,
    seed: int = 20261205,
    redo: tuple[str, ...] = (),
    redo_before: str = "",
) -> str:
    """Work through the plan; return "" when every page is done, or why it stopped early
    ("cap": the budget; "blocked": the source)."""
    jobs = read_jsonl(PLAN)
    if redo:  # pages whose latest results hold one of these statuses are worked on again
        latest: dict[tuple[str, int], dict] = {}
        for line in read_jsonl(out):
            latest[(line["wiki"], line["page_id"])] = line

        def wanted(line: dict) -> bool:
            if redo_before and line.get("at", "") >= redo_before:
                return False
            if "error" in line and "error" in redo:
                return True
            return any(
                r["add_status"] in redo or r["remove_status"] in redo
                for r in line.get("results", [])
            )

        again = {k for k, line in latest.items() if wanted(line)}
        jobs = [j for j in jobs if (j["wiki"], j["page_id"]) in again]
        print(f"redo: {len(jobs)} pages", flush=True)
    if sample:  # a dry run: pages drawn at random until ``sample`` links, each kind present
        rng = random.Random(seed)
        pool = [j for j in jobs if j["exists"]]
        rng.shuffle(pool)
        chosen, n = [], 0
        for pri in (0, 1, 2, 0, 1, 2, 0, 0, 1, 2):
            pick = next((j for j in pool if j["priority"] == pri and j not in chosen), None)
            if pick and n < sample:
                chosen.append(pick)
                n += len(pick["tasks"])
        jobs = chosen
    # a page is done when its latest line still answers its job (a monthly update asks again
    # for pages with a new link or a link gone since, and for pages that ended in an error)
    latest_lines: dict[tuple[str, int], dict] = {}
    for r in read_jsonl(out):
        latest_lines[(r["wiki"], r["page_id"])] = r
    done = (
        set()
        if redo
        else {
            (j["wiki"], j["page_id"])
            for j in jobs
            if not linkhistory.page_needs_work(j, latest_lines.get((j["wiki"], j["page_id"])))
        }
    )
    client = Client(
        LOG,
        limits=Limits(max_calls=BUDGET, max_bytes=10**12, kinds=("action",)),
        since=SINCE,
        respect_quiet=True,
    )
    summaries = linkhistory.Summaries(PHRASES)
    pages = 0
    errors_in_row = 0
    stopped = ""
    start = time.monotonic()
    calls_start = client.used()[0]
    for jb in jobs:
        if (jb["wiki"], jb["page_id"]) in done:
            continue
        if max_pages and pages >= max_pages:
            break
        tasks = [linkhistory.Task(**t) for t in jb["tasks"]]
        t0 = time.monotonic()
        counting = linkhistory.Counting(client)
        line = {"wiki": jb["wiki"], "page_id": jb["page_id"], "priority": jb["priority"]}
        try:
            if not jb["exists"]:
                results = [
                    linkhistory.Result(
                        t.key,
                        add_status="page_missing",
                        remove_status="page_missing" if t.gone else "",
                        removal_type="article_deleted" if t.gone else "",
                    )
                    for t in tasks
                ]
            else:
                results = linkhistory.run_page(
                    counting, jb["host"], jb["page_id"], tasks, summaries
                )
            line["results"] = [r.as_dict() for r in results]
            errors_in_row = 0
        except BudgetExceeded as exc:
            print(f"Stopped: {exc}", flush=True)
            stopped = "cap"
            break
        except SourceBlocked as exc:
            print(f"Stopped: {exc}", flush=True)
            stopped = "blocked"
            break
        except (ApiError, KeyError, ValueError, RuntimeError) as exc:
            line["error"] = f"{type(exc).__name__}: {getattr(exc, 'code', '') or exc}"[:200]
            errors_in_row += 1
        line.update(calls=counting.calls, seconds=round(time.monotonic() - t0, 2), at=now_utc())
        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, sort_keys=True) + "\n")
        pages += 1
        if pages % 50 == 0 or sample:
            used = client.used()[0]
            rate = (used - calls_start) / max(1e-9, (time.monotonic() - start) / 60)
            print(
                f"{now_utc()} pages {pages} (+{len(done)} before) calls {used:,} "
                f"({rate:.0f}/min) last {jb['wiki']} {jb['page_id']}: "
                + ", ".join(
                    f"{r['add_status']}/{r['remove_status'] or '-'}/{r['removal_type'] or '-'}"
                    for r in line.get("results", [])
                )[:300]
                + (f" ERROR {line['error']}" if "error" in line else ""),
                flush=True,
            )
        if errors_in_row >= 20:
            print("Stopped: 20 pages in a row ended in an error.", flush=True)
            stopped = "errors"
            break
    return stopped


#: Exit codes of ``run`` when it stops before the end of the plan (the monthly job goes on
#: with the step the next night).
STOP_CODES = {"cap": 3, "blocked": 4, "errors": 5}


def retype(since: str, until: str) -> dict:
    """Add the summary check to pages written from ``since`` to ``until`` without it: ask the
    summaries of their removing revisions (read in memory, yes or no kept) and append each
    changed page's line again."""
    from collections import defaultdict as dd

    from chattagcite.linkhistory import Result

    latest: dict[tuple[str, int], dict] = {}
    for line in read_jsonl(RESULTS):
        latest[(line["wiki"], line["page_id"])] = line
    host = {(j["wiki"], j["page_id"]): j["host"] for j in read_jsonl(PLAN)}
    todo = [
        line
        for line in latest.values()
        if since <= line.get("at", "") < until
        and any(
            r["remove_status"] == "found"
            and r["removal_type"] in linkhistory.TEXT_TYPES
            and r.get("summary_revert") is None
            for r in line.get("results", [])
        )
    ]
    by_host: dict[str, list[dict]] = dd(list)
    for line in todo:
        by_host[host[(line["wiki"], line["page_id"])]].append(line)
    client = Client(
        LOG,
        limits=Limits(max_calls=BUDGET, max_bytes=10**12, kinds=("action",)),
        since=SINCE,
        respect_quiet=True,
    )
    summaries = linkhistory.Summaries(PHRASES)
    changed = Counter()
    for h, lines in sorted(by_host.items()):
        results = {id(line): [Result(**r) for r in line["results"]] for line in lines}
        flat = [r for rs in results.values() for r in rs]
        counting = linkhistory.Counting(client)
        linkhistory.apply_summaries(counting, h, flat, summaries)
        for line in lines:
            new = [r.as_dict() for r in results[id(line)]]
            changed["reverts"] += sum(
                a["removal_type"] != b["removal_type"]
                for a, b in zip(line["results"], new, strict=True)
            )
            out = {**line, "results": new, "at": now_utc(), "retyped": "summaries"}
            out["calls"] = 0  # the retype's calls are counted in its summary
            with RESULTS.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(out, sort_keys=True) + "\n")
        changed["calls"] += counting.calls
        changed["pages"] += len(lines)
    return dict(changed)


def retype_v3(until: str) -> dict:
    """Bring pages written before ``until`` to the refined rules: type their paragraph and
    reference removals again from the two texts, then ask again the summaries of every removal
    typed by the texts (the revert words grew). Writes the changes (from, to, by edition) and
    appends each page's line again."""
    from collections import defaultdict as dd

    from chattagcite.linkhistory import Result

    latest: dict[tuple[str, int], dict] = {}
    for line in read_jsonl(RESULTS):
        latest[(line["wiki"], line["page_id"])] = line
    host: dict[tuple[str, int], str] = {}
    urls: dict[str, str] = {}
    for jb in read_jsonl(PLAN):
        host[(jb["wiki"], jb["page_id"])] = jb["host"]
        for tk in jb["tasks"]:
            urls[tk["key"]] = tk["url"]
    todo = [
        line
        for line in latest.values()
        if line.get("at", "") < until
        and any(
            r["remove_status"] == "found"
            and (
                r["removal_type"] in linkhistory.TEXT_TYPES
                or (r["removal_type"] == "revert" and r.get("summary_revert"))
            )
            for r in line.get("results", [])
        )
    ]
    client = Client(
        LOG,
        limits=Limits(max_calls=BUDGET, max_bytes=10**12, kinds=("action",)),
        since=SINCE,
        respect_quiet=True,
    )
    summaries = linkhistory.Summaries(PHRASES)
    pages: list[tuple[dict, list[Result], list[str]]] = []
    calls = 0
    for i, line in enumerate(todo, 1):
        results = [Result(**r) for r in line["results"]]
        before = [r.removal_type for r in results]
        counting = linkhistory.Counting(client)
        linkhistory.retype_texts(counting, host[(line["wiki"], line["page_id"])], results, urls)
        calls += counting.calls
        pages.append((line, results, before))
        if i % 200 == 0:
            print(f"{now_utc()} texts: {i} of {len(todo)} pages, {calls} calls", flush=True)
    by_host: dict[str, list[Result]] = dd(list)
    stuck: dict[str, list[Result]] = dd(list)  # summary reverts whose texts could not be read
    for line, results, _ in pages:
        h = host[(line["wiki"], line["page_id"])]
        for r in results:
            if r.remove_status != "found":
                continue
            if r.removal_type in linkhistory.TEXT_TYPES:
                r.summary_revert = None
                by_host[h].append(r)
            elif r.removal_type == "revert" and r.summary_revert:
                stuck[h].append(r)
    unreadable_now_unknown = 0
    for h in sorted(set(by_host) | set(stuck)):
        counting = linkhistory.Counting(client)
        linkhistory.apply_summaries(counting, h, by_host.get(h, []), summaries)
        if stuck.get(h):
            says = summaries.says_revert(counting, h, sorted({r.removed_rev for r in stuck[h]}))
            for r in stuck[h]:
                r.summary_revert = says.get(r.removed_rev)
                if not r.summary_revert:
                    r.removal_type = "unknown"
                    unreadable_now_unknown += 1
        calls += counting.calls
    changes: Counter = Counter()
    by_edition: dict[str, Counter] = dd(Counter)
    for line, results, before in pages:
        for old, r in zip(before, results, strict=True):
            if old != r.removal_type:
                changes[f"{old} -> {r.removal_type}"] += 1
                by_edition[line["wiki"]][f"{old} -> {r.removal_type}"] += 1
        out = {
            **line,
            "results": [r.as_dict() for r in results],
            "at": now_utc(),
            "retyped": "rules_v3",
            "calls": 0,
        }
        with RESULTS.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(out, sort_keys=True) + "\n")
    summary = {
        "until": until,
        "pages": len(pages),
        "removals_typed_by_texts": sum(
            1 for _, rs, _ in pages for r in rs if r.remove_status == "found"
        ),
        "calls": calls,
        "changed": sum(changes.values()),
        "summary_reverts_unreadable_now_unknown": unreadable_now_unknown,
        "changes": dict(changes.most_common()),
        "by_edition": {
            w: dict(c) for w, c in sorted(by_edition.items(), key=lambda kv: -sum(kv[1].values()))
        },
    }
    out_dir = Path("data/interim/s3/results")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "retype_changes.json").write_text(json.dumps(summary, indent=1))
    return summary


def status(path: Path = RESULTS) -> dict:
    every = read_jsonl(path)
    latest: dict[tuple[str, int], dict] = {}
    for line in every:
        latest[(line["wiki"], line["page_id"])] = line
    lines = list(latest.values())
    res = [r for line in lines for r in line.get("results", [])]
    out = {
        "pages_done": len(lines),
        "pages_with_error": sum("error" in x for x in lines),
        "links_done": len(res),
        "calls": sum(x.get("calls", 0) for x in every),
        "calls_per_link": round(sum(x.get("calls", 0) for x in every) / max(1, len(res)), 2),
        "lines": len(every),
        "add_status": dict(Counter(r["add_status"] for r in res)),
        "remove_status": dict(Counter(r["remove_status"] for r in res if r["remove_status"])),
        "removal_type": dict(Counter(r["removal_type"] for r in res if r["removal_type"])),
        "errors": dict(Counter(x["error"].split(":")[0] for x in lines if "error" in x)),
    }
    plan_pages = len(read_jsonl(PLAN))
    out["pages_left"] = plan_pages - len({(x["wiki"], x["page_id"]) for x in lines})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan")
    r = sub.add_parser("run")
    r.add_argument("--sample", type=int, default=0)
    r.add_argument("--out", default=str(RESULTS))
    r.add_argument("--max-pages", type=int, default=0)
    r.add_argument("--redo-status", nargs="*", default=[])
    r.add_argument("--redo-before", default="", help="only pages written before this ISO time")
    rt = sub.add_parser("retype")
    rt.add_argument("--since", required=True)
    rt.add_argument("--until", required=True)
    rv = sub.add_parser("retype-v3")
    rv.add_argument("--until", required=True)
    s = sub.add_parser("status")
    s.add_argument("--file", default=str(RESULTS))
    args = ap.parse_args()
    exit_cleanly_on_term()
    if args.cmd == "plan":
        print(json.dumps(plan(), indent=1))
    elif args.cmd == "run":
        stopped = run(
            sample=args.sample,
            out=Path(args.out),
            max_pages=args.max_pages,
            redo=tuple(args.redo_status),
            redo_before=args.redo_before,
        )
        return STOP_CODES.get(stopped, 0)
    elif args.cmd == "retype-v3":
        print(json.dumps(retype_v3(args.until), indent=1))
    elif args.cmd == "retype":
        print(json.dumps(retype(args.since, args.until), indent=1))
    else:
        print(json.dumps(status(Path(args.file)), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
