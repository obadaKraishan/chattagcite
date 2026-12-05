"""EventStreams ``page-links-change`` as a second source of additions: how far back it replays,
and a pilot of one day compared with English edit filter 1346 for the same hours.

    python scripts/s3_eventstreams.py probe                 # the oldest event still served
    python scripts/s3_eventstreams.py pilot --start 2026-12-03T00:00:00Z --hours 24
    python scripts/s3_eventstreams.py compare --start 2026-12-03T00:00:00Z --hours 24

The pilot replays the stream from ``--start``, reconnecting when the service closes a
connection, and stops at the end of the window or at the byte cap. Each event's ``performer``
and user fields are dropped as it is read; only tagged external links added on Wikipedias are
kept (no page id or revision on a user page), and the rest is counted. Outputs go to
data/interim/eventstreams/.
"""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import time
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

from chattagcite import eventstream
from chattagcite.http import BudgetExceeded, Client, Limits, now_utc
from chattagcite.tables import read

OUT = Path("data/interim/eventstreams")
#: The stream merges one topic per data centre; on replay the sparse one runs far ahead, so the
#: window is done only when both have passed its end.
TOPICS = ("eqiad.mediawiki.page-links-change", "codfw.mediawiki.page-links-change")
LOG = Path("data/usage_log.csv")
MAX_BYTES = 5_000_000_000


def client(since: str) -> Client:
    return Client(
        LOG,
        limits=Limits(
            max_calls=2_000, max_bytes=MAX_BYTES, max_file_bytes=MAX_BYTES, kinds=("stream",)
        ),
        since=since,
        timeout=120.0,
    )


def parse_dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def probe(since: str = "2026-11-01T00:00:00Z", n: int = 500, cap: int = 100_000) -> dict:
    """Ask for events since a time before any retention; the oldest served is the window."""
    c = client(now_utc())
    dts = []
    oldest: dict[str, str] = {}
    with c.stream(f"{eventstream.STREAM_URL}?since={since}") as src:
        for _, data in eventstream.sse_events(src):
            ev = eventstream.parse(data)
            if ev is None:
                continue
            meta = ev.get("meta", {})
            dt, topic = meta.get("dt", ""), str(meta.get("topic", "?"))
            dts.append(dt)
            oldest[topic] = min(oldest.get(topic, dt), dt)
            if (len(dts) >= n and all(x in oldest for x in TOPICS)) or len(dts) >= cap:
                break
    out = {
        "asked_since": since,
        "events_read": len(dts),
        "oldest_dt": min(dts),
        "oldest_dt_by_topic": oldest,
        "newest_dt": max(dts),
        "probed_at": now_utc(),
    }
    out["days_back"] = round(
        (parse_dt(out["probed_at"]) - parse_dt(out["oldest_dt"])).total_seconds() / 86400, 2
    )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "retention_probe.json").write_text(json.dumps(out, indent=1))
    return out


def pilot(start: str, hours: float) -> dict:
    begin = parse_dt(start)
    end = begin + timedelta(hours=hours)
    t_start = now_utc()
    c = client(t_start)
    OUT.mkdir(parents=True, exist_ok=True)
    adds_path = OUT / "pilot_adds.jsonl"
    if adds_path.exists():
        sys.exit(f"{adds_path} exists; move it away to run the pilot again")
    counts: Counter = Counter()
    by_wiki: Counter = Counter()
    removed_by_wiki: Counter = Counter()
    seen: dict[str, datetime] = {}
    newest = begin
    by_topic: dict[str, datetime] = {}  # the newest event read from each topic
    since = begin
    connections = 0
    t0 = time.monotonic()
    done = False
    with adds_path.open("w", encoding="utf-8") as out:
        while not done:
            connections += 1
            try:
                with c.stream(f"{eventstream.STREAM_URL}?since={iso(since)}") as src:
                    for _, data in eventstream.sse_events(src):
                        ev = eventstream.parse(data)
                        if ev is None:
                            continue
                        meta = ev.get("meta", {})
                        eid, dt = meta.get("id", ""), meta.get("dt", "")
                        if not dt:
                            continue
                        when = parse_dt(dt)
                        if eid in seen:
                            continue
                        seen[eid] = when
                        newest = max(newest, when)
                        topic = str(meta.get("topic", "?"))
                        by_topic[topic] = max(by_topic.get(topic, when), when)
                        if when < begin or when >= end:
                            counts["events_outside_window"] += 1
                            # the topics interleave: done when both have passed the end
                            if all(
                                by_topic.get(x, begin) >= end + timedelta(minutes=10)
                                for x in TOPICS
                            ):
                                done = True
                                break
                            continue
                        counts["events"] += 1
                        if not eventstream.is_wikipedia(ev):
                            continue
                        counts["wikipedia_events"] += 1
                        for link in ev.get("removed_links") or []:
                            if link.get("external") and eventstream.patterns.find(
                                str(link.get("link", ""))
                            ):
                                removed_by_wiki[ev["database"]] += 1
                        for add in eventstream.tagged_adds(ev):
                            by_wiki[add.wiki] += 1
                            counts["tagged_adds"] += 1
                            out.write(json.dumps(asdict(add), sort_keys=True) + "\n")
                        if counts["events"] % 200_000 == 0:
                            used = c.used()[1]
                            print(
                                f"{now_utc()} events {counts['events']:,} at {dt} "
                                f"bytes {used / 1e9:.2f} GB tagged {counts['tagged_adds']}",
                                flush=True,
                            )
                        if len(seen) > 400_000:  # keep only the ids near the newest time
                            cut = newest - timedelta(minutes=30)
                            seen = {k: v for k, v in seen.items() if v >= cut}
            except BudgetExceeded as exc:
                counts["stopped_at_byte_cap"] = 1
                print(f"Stopped: {exc}", flush=True)
                break
            except (TimeoutError, ConnectionError, OSError, http.client.HTTPException) as exc:
                counts["reconnects_after_error"] += 1
                print(f"{now_utc()} reconnect after {type(exc).__name__}", flush=True)
            if not done:
                since = min(by_topic.get(x, begin) for x in TOPICS) - timedelta(minutes=2)
                if connections > 400:
                    break
    _, nbytes = c.used()
    summary = {
        "window_start": iso(begin),
        "window_end": iso(end),
        "newest_event_read": iso(newest),
        "newest_by_topic": {k: iso(v) for k, v in by_topic.items()},
        "complete": done,
        "connections": connections,
        "bytes": nbytes,
        "seconds": round(time.monotonic() - t0),
        **dict(counts),
        "tagged_adds_by_wiki": dict(by_wiki.most_common()),
        "tagged_removals_by_wiki": dict(removed_by_wiki.most_common()),
    }
    (OUT / "pilot_summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def compare(start: str, hours: float) -> dict:
    """English: the stream's tagged additions against the filter route's, same hours."""
    begin = parse_dt(start)
    end = begin + timedelta(hours=hours)
    adds = [json.loads(x) for x in (OUT / "pilot_adds.jsonl").open(encoding="utf-8")]
    en = [a for a in adds if a["wiki"] == "enwiki"]
    filt = [
        r
        for r in read(Path("data/interim/tables/enwiki_filter_additions.parquet"))
        if begin <= r["timestamp"] < end
    ]

    # The stream percent-encodes a link's query separators (%3F, %3D, %26): compare decoded.
    for r in en:
        r["url"] = unquote(r["url"])
    for r in filt:
        r["url"] = unquote(r["url"])

    def listed(rows: list[dict], rev: str) -> set[tuple]:
        return {(r[rev], r["url"]) for r in rows if r[rev] is not None}

    s_keys = listed(en, "rev_id")
    f_keys = listed(filt, "rev_id")
    s_revs = {r["rev_id"] for r in en if r["rev_id"] is not None}
    f_revs = {r["rev_id"] for r in filt if r["rev_id"] is not None}
    s_page_url = {(r["page_id"], r["url"]) for r in en if r["page_id"] is not None}
    f_page_url = {(r["page_id"], r["url"]) for r in filt if r["page_id"] is not None}
    out = {
        "window": [iso(begin), iso(end)],
        "stream_tagged_adds": len(en),
        "stream_tagged_adds_articles": sum(r["namespace"] == 0 for r in en),
        "stream_user_pages": sum(r["namespace"] in (2, 3) for r in en),
        "stream_revisions": len(s_revs),
        "filter_tagged_adds": len(filt),
        "filter_tagged_adds_articles": sum(r["namespace"] == 0 for r in filt),
        "filter_user_pages": sum(r["namespace"] in (2, 3) for r in filt),
        "filter_revisions": len(f_revs),
        "both_rev_and_url": len(s_keys & f_keys),
        "stream_only_rev_and_url": len(s_keys - f_keys),
        "filter_only_rev_and_url": len(f_keys - s_keys),
        "both_page_and_url": len(s_page_url & f_page_url),
        "stream_only_page_and_url": len(s_page_url - f_page_url),
        "filter_only_page_and_url": len(f_page_url - s_page_url),
        "revisions_both": len(s_revs & f_revs),
        "revisions_stream_only": len(s_revs - f_revs),
        "revisions_filter_only": len(f_revs - s_revs),
        "stream_only_by_namespace": dict(
            Counter(r["namespace"] for r in en if (r["page_id"], r["url"]) not in f_page_url)
        ),
        "filter_only_by_namespace": dict(
            Counter(r["namespace"] for r in filt if (r["page_id"], r["url"]) not in s_page_url)
        ),
    }
    (OUT / "pilot_vs_filter.json").write_text(json.dumps(out, indent=1))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe")
    p.add_argument("--since", default="2026-11-01T00:00:00Z")
    for name in ("pilot", "compare"):
        q = sub.add_parser(name)
        q.add_argument("--start", required=True)
        q.add_argument("--hours", type=float, default=24.0)
    args = ap.parse_args()
    if args.cmd == "probe":
        res = probe(args.since)
    elif args.cmd == "pilot":
        res = pilot(args.start, args.hours)
    else:
        res = compare(args.start, args.hours)
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
