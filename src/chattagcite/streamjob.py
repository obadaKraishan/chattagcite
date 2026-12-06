"""The stream job: replay EventStreams ``page-links-change`` every few days and keep the tagged
links added to and removed from Wikipedias, so that links added and removed between two monthly
dumps are not lost.

One run (``run``):

1. **Due or not.** A replay is due when the store's oldest topic position (the last event read
   from that topic) is ``REPLAY_AFTER_DAYS`` days old or more, so a run that stopped is tried
   again the next night. The first replay starts from each topic's oldest retained event.
2. **The window.** It ends at ``end``, the run's start less ``END_MARGIN``. The stream merges one
   topic per data centre and, on replay, the sparse one runs ahead, so a topic is done at its
   first event at or after ``end``, and the window is done when both are. A topic that sends
   nothing for ``IDLE_MINUTES`` while the others are done and the reader is past ``end`` (at the
   live edge) is done too: it had nothing more before ``end``.
3. **Positions.** Each topic's position is its last event's offset and time. A connection asks
   for each topic from a timestamp ``RESUME_BACK`` before its position (``Last-Event-ID``, one
   entry per topic: the server's own id names the other topic by ``offset: -1``, its live end,
   which would skip it), and events at or before the position are dropped as repeats. A first
   offset past the position plus one is a gap (the Mac was off longer than the stream keeps),
   recorded with its offsets and times. The service's hourly canary events take offsets too:
   they move the position and are counted, never kept.
4. **Caps.** ``FIRST_CAP`` bytes for the first replay; after it, ``RUN_CAP`` a run and
   ``MONTH_CAP`` a calendar month (the first replay not counted). Over a cap the run stops
   cleanly: the window is written up to the positions read, and the next run goes on from there.
5. **What is kept** (``eventstream.tagged_changes``): edition, namespace, page id, the title of
   an article only, the URL and its tag, added or removed, the revision id and event time (for
   the jobs, not for publication), the yes/no bot flag, and the stream position. Changes on user
   pages and URLs pointing at user pages are counted by edition, never listed.
6. **Written once** on the data drive: ``windows/<id>/changes.parquet`` (read-only), a line in
   ``manifest.jsonl``, the window's topics and gaps in ``coverage.csv``, then ``state.json``.

``--dry-run`` sends no request: it says whether a replay is due, from where, to when and with
which cap. Exit codes: 0 done or not due, 2 a check failed, 3 a cap stopped the run, 4 the
network or the stream stopped it (an HTTP 403 stops it at once).
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import http.client
import json
import os
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Any

from chattagcite import eventstream, privacy
from chattagcite.eventstream import Change, Counted
from chattagcite.http import SourceBlocked

TOPICS = ("eqiad.mediawiki.page-links-change", "codfw.mediawiki.page-links-change")
REPLAY_AFTER_DAYS = 3
END_MARGIN = timedelta(minutes=10)
RESUME_BACK = timedelta(minutes=5)
IDLE_MINUTES = 15
FIRST_SINCE = timedelta(days=60)  # older than any retention: the oldest retained event
GB = 1_000_000_000
FIRST_CAP = 30 * GB
RUN_CAP = 25 * GB
MONTH_CAP = 100 * GB
MIN_RUN_BYTES = 1 * GB  # a run with less room than this under the month's cap does not start
MAX_RECONNECTS = 40
COVERAGE_FIELDS = (
    "window_id",
    "topic",
    "kind",
    "first_offset",
    "last_offset",
    "first_dt",
    "last_dt",
    "events",
)

OpenStream = Callable[[str], contextlib.AbstractContextManager[IO[bytes]]]


class CapReached(RuntimeError):
    """The run's byte cap was reached (raised by the opener's byte guard)."""


def parse_dt(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Position:
    offset: int
    dt: str


@dataclass
class Store:
    """The stream's files on the data drive."""

    root: Path

    @property
    def state_path(self) -> Path:
        return self.root / "state.json"

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.jsonl"

    @property
    def coverage_path(self) -> Path:
        return self.root / "coverage.csv"

    def window_dir(self, window_id: str) -> Path:
        return self.root / "windows" / window_id

    def state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {}
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def positions(self) -> dict[str, Position]:
        return {t: Position(**p) for t, p in self.state().get("topics", {}).items()}

    def manifest(self) -> list[dict[str, Any]]:
        if not self.manifest_path.exists():
            return []
        lines = self.manifest_path.read_text(encoding="utf-8").splitlines()
        return [json.loads(x) for x in lines if x.strip()]


@dataclass
class Plan:
    due: bool
    first: bool
    end: str
    cap_bytes: int
    reason: str
    positions: dict[str, dict[str, Any]] = field(default_factory=dict)


def month_bytes(manifest: list[dict[str, Any]], now: datetime) -> int:
    """Bytes of this calendar month's runs (UTC), the first replay not counted."""
    month = now.strftime("%Y-%m")
    return sum(
        int(m.get("bytes", 0))
        for m in manifest
        if str(m.get("started", "")).startswith(month) and not m.get("first_replay")
    )


def plan(store: Store, now: datetime) -> Plan:
    """Whether a replay is due now, to when, and with how many bytes at most."""
    pos = store.positions()
    end = now - END_MARGIN
    as_dict = {t: asdict(p) for t, p in pos.items()}
    if not pos:
        return Plan(True, True, iso(end), FIRST_CAP, "first replay", as_dict)
    # a topic with no position yet (it sent nothing so far) starts from its oldest event
    oldest = min(parse_dt(p.dt) for p in pos.values())
    if now - oldest < timedelta(days=REPLAY_AFTER_DAYS):
        return Plan(False, False, iso(end), 0, f"the store reaches {iso(oldest)}: not due", as_dict)
    room = MONTH_CAP - month_bytes(store.manifest(), now)
    cap = min(RUN_CAP, room)
    if cap < MIN_RUN_BYTES:
        return Plan(False, False, iso(end), 0, "the month's cap is reached", as_dict)
    return Plan(True, False, iso(end), cap, f"the store reaches {iso(oldest)}", as_dict)


def resume_header(positions: dict[str, Position | None], first_since: datetime) -> str:
    """``Last-Event-ID``: each topic from a timestamp a little before its position."""
    out = []
    for t in TOPICS:
        p = positions.get(t)
        when = parse_dt(p.dt) - RESUME_BACK if p is not None else first_since
        out.append({"topic": t, "partition": 0, "timestamp": int(when.timestamp() * 1000)})
    return json.dumps(out, separators=(",", ":"))


@dataclass
class TopicRun:
    start: Position | None  # the stored position before the window
    first: Position | None = None
    last: Position | None = None
    events: int = 0
    ended: str = ""  # passed | idle | cap | network
    gaps: list[dict[str, Any]] = field(default_factory=list)
    last_wall: float = 0.0


@dataclass
class Result:
    window_id: str
    started: str
    end: str
    first_replay: bool
    topics: dict[str, TopicRun]
    rows: list[Change]
    counted: dict[str, Counted]
    counts: Counter
    connections: int = 0
    reconnects: int = 0
    bytes: int = 0
    stopped: str = ""  # "" | cap | network

    @property
    def complete(self) -> bool:
        return not self.stopped and all(t.ended in ("passed", "idle") for t in self.topics.values())


def replay(
    open_stream: OpenStream,
    names: dict[str, frozenset[str]],
    positions: dict[str, Position],
    first: bool,
    started: datetime,
    end: datetime,
    wall: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    bytes_read: Callable[[], int] = lambda: 0,
    say: Callable[[str], None] = lambda _: None,
) -> Result:
    """Read the stream from the positions to ``end``; see the module's docstring."""
    window_id = started.strftime("%Y%m%dT%H%M%SZ")
    topics = {t: TopicRun(start=positions.get(t)) for t in TOPICS}
    for tr in topics.values():
        tr.last = tr.start
    res = Result(window_id, iso(started), iso(end), first, topics, [], {}, Counter())
    first_since = started - FIRST_SINCE
    end_wall = end.timestamp()
    idle = IDLE_MINUTES * 60
    seen_rows: set[tuple[str, int, str, str]] = set()
    failures = 0

    def all_done() -> bool:
        return all(tr.ended for tr in topics.values())

    while not all_done():
        header = resume_header({t: tr.last for t, tr in topics.items()}, first_since)
        res.connections += 1
        try:
            with open_stream(header) as src:
                failures = 0
                for _, data in eventstream.sse_events(src):
                    now = wall()
                    # a topic quiet at the live edge has nothing more before the window's end
                    if now >= end_wall + idle and any(tr.ended for tr in topics.values()):
                        for tr in topics.values():
                            if not tr.ended and now - max(tr.last_wall, end_wall) >= idle:
                                tr.ended = "idle"
                    if all_done():
                        break
                    ev, by_bot = eventstream.read_event(data, keep_canary=True)
                    if ev is None:
                        continue
                    meta = ev.get("meta", {})
                    t, off, dt = meta.get("topic"), meta.get("offset"), meta.get("dt")
                    if t not in topics or off is None or not dt:
                        res.counts["events_unplaced"] += 1
                        continue
                    tr = topics[t]
                    off = int(off)
                    tr.last_wall = now
                    if tr.ended:
                        continue
                    if tr.last is not None and off <= tr.last.offset:
                        res.counts["repeats_dropped"] += 1
                        continue
                    if parse_dt(dt) >= end:
                        tr.ended = "passed"
                        continue
                    if tr.last is not None and off > tr.last.offset + 1:
                        tr.gaps.append(
                            {
                                "after_offset": tr.last.offset,
                                "after_dt": tr.last.dt,
                                "next_offset": off,
                                "next_dt": dt,
                                "missing_offsets": off - tr.last.offset - 1,
                            }
                        )
                    tr.last = Position(off, dt)
                    if tr.first is None:
                        tr.first = tr.last
                    if meta.get("domain") == "canary":  # a test event: it takes an offset only
                        res.counts["canary_events"] += 1
                        continue
                    tr.events += 1
                    res.counts["events"] += 1
                    if not eventstream.is_wikipedia(ev):
                        continue
                    res.counts["wikipedia_events"] += 1
                    if by_bot is None:
                        res.counts["wikipedia_events_without_bot_flag"] += 1
                    for row in eventstream.tagged_changes(ev, by_bot, names, res.counted):
                        key = (row.topic, row.offset, row.action, row.url)
                        if key not in seen_rows:
                            seen_rows.add(key)
                            res.rows.append(row)
                    if res.counts["events"] % 250_000 == 0:
                        say(
                            f"events {res.counts['events']:,}; "
                            + "; ".join(
                                f"{k[:5]} at {v.last.dt if v.last else '-'}"
                                for k, v in topics.items()
                            )
                            + f"; {bytes_read() / GB:.2f} GB; kept {len(res.rows)}"
                        )
        except CapReached:
            res.stopped = "cap"
        except SourceBlocked as exc:  # a 403 or a source that keeps failing: never work around it
            say(f"stop: {exc}")
            res.stopped = "blocked"
        except (
            TimeoutError,
            ConnectionError,
            OSError,
            http.client.HTTPException,
            RuntimeError,
        ) as exc:
            res.reconnects += 1
            failures += 1
            say(f"reconnect after {type(exc).__name__} ({failures} in a row)")
            if failures > 5 or res.reconnects > MAX_RECONNECTS:
                res.stopped = "network"
            else:
                sleep(min(60.0, 5.0 * 2 ** (failures - 1)))
        if res.stopped:
            for tr in topics.values():
                if not tr.ended:
                    tr.ended = res.stopped
            break
    res.bytes = bytes_read()
    return res


ROW_FIELDS = (
    ("wiki", "string"),
    ("namespace", "int32"),
    ("page_id", "int64"),
    ("title", "string"),
    ("action", "string"),
    ("url", "string"),
    ("tag", "string"),
    ("rev_id", "int64"),
    ("event_time", "timestamp"),
    ("by_bot", "bool"),
    ("topic", "string"),
    ("offset", "int64"),
)


def rows_table(rows: list[Change]) -> Any:
    import pyarrow as pa

    types = {
        "string": pa.string(),
        "int32": pa.int32(),
        "int64": pa.int64(),
        "bool": pa.bool_(),
        "timestamp": pa.timestamp("ms", tz="UTC"),
    }
    schema = pa.schema([(n, types[t]) for n, t in ROW_FIELDS])
    ordered = sorted(rows, key=lambda r: (r.topic, r.offset, r.action, r.url))
    cols: dict[str, list[Any]] = {n: [] for n, _ in ROW_FIELDS}
    for r in ordered:
        d = asdict(r)
        d["event_time"] = parse_dt(d["event_time"])
        for n, _ in ROW_FIELDS:
            cols[n].append(d[n])
    return pa.table(cols, schema=schema)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def summary(res: Result, finished: datetime) -> dict[str, Any]:
    by_wiki: dict[str, Counter] = {}
    for r in res.rows:
        by_wiki.setdefault(r.wiki, Counter())[r.action] += 1
    bot = sum(r.by_bot is True for r in res.rows)
    flagged = sum(r.by_bot is not None for r in res.rows)
    return {
        "window_id": res.window_id,
        "started": res.started,
        "finished": iso(finished),
        "end": res.end,
        "first_replay": res.first_replay,
        "complete": res.complete,
        "stopped": res.stopped,
        "topics": {
            t: {
                "from": asdict(tr.start) if tr.start else None,
                "first": asdict(tr.first) if tr.first else None,
                "last": asdict(tr.last) if tr.last else None,
                "events": tr.events,
                "ended": tr.ended,
                "gaps": tr.gaps,
            }
            for t, tr in res.topics.items()
        },
        "events": res.counts["events"],
        "wikipedia_events": res.counts["wikipedia_events"],
        "wikipedia_events_without_bot_flag": res.counts["wikipedia_events_without_bot_flag"],
        "repeats_dropped": res.counts["repeats_dropped"],
        "events_unplaced": res.counts["events_unplaced"],
        "canary_events": res.counts["canary_events"],
        "rows": len(res.rows),
        "rows_added": sum(r.action == "added" for r in res.rows),
        "rows_removed": sum(r.action == "removed" for r in res.rows),
        "rows_by_bot": bot,
        "rows_with_bot_flag": flagged,
        "bot_share": round(bot / flagged, 4) if flagged else None,
        "rows_by_edition": {
            w: dict(c) for w, c in sorted(by_wiki.items(), key=lambda kv: -sum(kv[1].values()))
        },
        "counted_not_listed": {
            w: asdict(c) for w, c in sorted(res.counted.items()) if any(asdict(c).values())
        },
        "bytes": res.bytes,
        "connections": res.connections,
        "reconnects": res.reconnects,
    }


def write_window(store: Store, res: Result, finished: datetime) -> dict[str, Any]:
    """Write the window once: its rows, its manifest line, its coverage, then the state."""
    import pyarrow.parquet as pq

    folder = store.window_dir(res.window_id)
    if folder.exists():
        raise FileExistsError(f"window {res.window_id} exists; a window is written once")
    folder.mkdir(parents=True)
    path = folder / "changes.parquet"
    tmp = folder / "changes.parquet.part"
    pq.write_table(rows_table(res.rows), tmp, compression="zstd")
    tmp.rename(path)
    path.chmod(0o444)
    entry = summary(res, finished)
    entry["file"] = f"windows/{res.window_id}/changes.parquet"
    entry["file_sha256"] = _sha256(path)
    entry["file_bytes"] = path.stat().st_size
    with store.manifest_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    new = not store.coverage_path.exists()
    with store.coverage_path.open("a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(COVERAGE_FIELDS)
        for t, tr in res.topics.items():
            for g in tr.gaps:
                w.writerow(
                    [
                        res.window_id,
                        t,
                        "gap",
                        g["after_offset"] + 1,
                        g["next_offset"] - 1,
                        g["after_dt"],
                        g["next_dt"],
                        0,
                    ]
                )
            if tr.first is not None and tr.last is not None:
                w.writerow(
                    [
                        res.window_id,
                        t,
                        "window",
                        tr.first.offset,
                        tr.last.offset,
                        tr.first.dt,
                        tr.last.dt,
                        tr.events,
                    ]
                )
    state = store.state()
    topics = state.get("topics", {})
    for t, tr in res.topics.items():
        if tr.last is not None:
            topics[t] = asdict(tr.last)
    state.update(
        topics=topics,
        windows=int(state.get("windows", 0)) + 1,
        first_replay_done=True,
        updated=iso(finished),
    )
    tmp_state = store.state_path.with_suffix(".tmp")
    tmp_state.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp_state, store.state_path)
    return entry


def client_opener(client: Any, cap: int) -> tuple[OpenStream, Callable[[], int]]:
    """An opener on the project's client (shared lock, User-Agent, usage log) with ``cap``."""
    from chattagcite.http import BudgetExceeded

    @contextlib.contextmanager
    def open_stream(last_event_id: str) -> Iterator[IO[bytes]]:
        try:
            with client.stream(
                eventstream.STREAM_URL, headers={"Last-Event-ID": last_event_id}
            ) as src:

                class _Guarded:
                    def read(self, n: int = -1) -> bytes:
                        try:
                            return src.read(n)
                        except BudgetExceeded as exc:
                            raise CapReached(str(exc)) from None

                yield _Guarded()  # type: ignore[misc]
        except BudgetExceeded as exc:
            raise CapReached(str(exc)) from None

    def bytes_read() -> int:
        return client.used()[1]

    return open_stream, bytes_read


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--store", type=Path, default=Path("data/raw/stream"))
    r.add_argument("--names", type=Path, default=Path("data/interim/siteinfo/user_namespaces.json"))
    r.add_argument("--log", type=Path, default=Path("data/usage_log.csv"))
    r.add_argument("--dry-run", action="store_true")
    s = sub.add_parser("status")
    s.add_argument("--store", type=Path, default=Path("data/raw/stream"))
    args = ap.parse_args(argv)
    store = Store(args.store)
    now = datetime.now(timezone.utc)
    if args.cmd == "status":
        m = store.manifest()
        print(
            json.dumps(
                {"state": store.state(), "windows": len(m), "month_bytes": month_bytes(m, now)},
                indent=1,
            )
        )
        return 0
    if not store.root.parent.exists():
        print(f"stop: the store's folder ({store.root.parent.name}) is not there", flush=True)
        return 2
    if not args.names.exists():
        print("stop: the user-namespace names are missing (the user-page rule fails closed)")
        return 2
    names = privacy.load_names(args.names)
    p = plan(store, now)
    print(json.dumps({"plan": asdict(p)}, indent=1), flush=True)
    if args.dry_run or not p.due:
        return 0
    store.root.mkdir(parents=True, exist_ok=True)
    from chattagcite.http import Client, Limits

    started = now
    client = Client(
        args.log,
        limits=Limits(
            max_calls=500, max_bytes=p.cap_bytes, max_file_bytes=p.cap_bytes, kinds=("stream",)
        ),
        since=iso(started).replace("Z", ".000Z"),
        timeout=120.0,
    )
    open_stream, bytes_read = client_opener(client, p.cap_bytes)

    def say(msg: str) -> None:
        print(f"{datetime.now(timezone.utc):%H:%M:%SZ} {msg}", flush=True)

    res = replay(
        open_stream,
        names,
        store.positions(),
        p.first,
        started,
        parse_dt(p.end),
        bytes_read=bytes_read,
        say=say,
    )
    entry = write_window(store, res, datetime.now(timezone.utc))
    brief = {
        k: entry[k]
        for k in (
            "window_id",
            "complete",
            "stopped",
            "events",
            "rows",
            "rows_added",
            "rows_removed",
            "bot_share",
            "bytes",
        )
    }
    brief["topics"] = {
        t[:5]: {k: v[k] for k in ("first", "last", "ended")} for t, v in entry["topics"].items()
    }
    print(json.dumps({"window": brief}, indent=1), flush=True)
    if res.stopped == "cap":
        return 3
    if res.stopped in ("network", "blocked"):
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
