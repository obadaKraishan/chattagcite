"""The stream job, on invented events only (no real page, account or link)."""

from __future__ import annotations

import contextlib
import io
import json
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from chattagcite import eventstream, streamjob
from chattagcite.http import SourceBlocked
from chattagcite.privacy import names_by_host
from chattagcite.streamjob import Position, Store

CODFW, EQIAD = streamjob.TOPICS[1], streamjob.TOPICS[0]
NAMES = names_by_host({"en.wikipedia.org": ["Zzuser", "Zzuser talk"]})
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
TAGGED = "https://a.example/x?utm_source=chatgpt.com"


def dt(minutes: float) -> str:
    return (T0 + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def ev(topic, offset, minutes, ns=0, added=(), removed=(), bot=False, db="enwiki", title="Zz_a"):
    return {
        "$schema": "/mediawiki/page/links-change/1.0.0",
        "database": db,
        "meta": {
            "domain": "en.wikipedia.org" if db == "enwiki" else "www.wikidata.org",
            "dt": dt(minutes),
            "topic": topic,
            "partition": 0,
            "offset": offset,
        },
        "page_id": 70 + offset,
        "page_namespace": ns,
        "page_title": title,
        "rev_id": 900 + offset,
        "performer": {"user_text": "Zz invented", "user_id": 1, "user_is_bot": bot},
        "comment": "invented",
        "added_links": [{"link": u, "external": True} for u in added],
        "removed_links": [{"link": u, "external": True} for u in removed],
    }


def sse(events: list[dict]) -> bytes:
    out = b": ok\n\n"
    for e in events:
        out += b"event: message\nid: [1]\ndata: " + json.dumps(e).encode() + b"\n\n"
    return out


class Breaks(io.BytesIO):
    """A stream that fails after its bytes run out."""

    def read(self, n: int = -1) -> bytes:
        data = super().read(n)
        if not data:
            raise ConnectionError("invented drop")
        return data


class Opener:
    def __init__(self, scripts: list) -> None:
        self.scripts = list(scripts)
        self.headers: list[list[dict]] = []

    @contextlib.contextmanager
    def __call__(self, header: str):
        self.headers.append(json.loads(header))
        nxt = self.scripts.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        yield nxt


def run(opener, positions=None, first=True, end_minutes=100, wall=None):
    started = T0 + timedelta(minutes=end_minutes) + streamjob.END_MARGIN
    clock = wall or (lambda: (T0 + timedelta(minutes=end_minutes)).timestamp())
    return streamjob.replay(
        opener,
        NAMES,
        positions or {},
        first,
        started,
        T0 + timedelta(minutes=end_minutes),
        wall=clock,
        sleep=lambda _: None,
    )


def test_read_event_reads_the_bot_flag_then_drops_people() -> None:
    e, bot = eventstream.read_event(json.dumps(ev(CODFW, 1, 1, bot=True)))
    assert bot is True
    assert e is not None and "performer" not in e and "comment" not in e
    assert eventstream.read_event("not json") == (None, None)
    canary = ev(CODFW, 1, 1)
    canary["meta"]["domain"] = "canary"
    assert eventstream.read_event(json.dumps(canary)) == (None, None)
    no_flag = ev(CODFW, 1, 1)
    del no_flag["performer"]
    assert eventstream.read_event(json.dumps(no_flag))[1] is None


def test_tagged_changes_keep_facts_and_count_user_pages() -> None:
    counted: dict = {}
    to_user = "https://en.wikipedia.org/wiki/Zzuser:Someone?utm_source=chatgpt.com"
    unknown = "https://xx.wikipedia.org/wiki/Zzns:Someone%3Futm_source%3Dchatgpt.com"
    e = ev(CODFW, 5, 1, added=[TAGGED, "https://b.example/y", to_user, unknown], removed=[TAGGED])
    rows = eventstream.tagged_changes(e, False, NAMES, counted)
    assert [(r.action, r.url) for r in rows] == [("added", TAGGED), ("removed", TAGGED)]
    r = rows[0]
    assert (r.wiki, r.namespace, r.page_id, r.title, r.tag) == ("enwiki", 0, 75, "Zz a", "chatgpt")
    assert (r.rev_id, r.by_bot, r.topic, r.offset) == (905, False, CODFW, 5)
    assert not {"performer", "user", "user_text", "comment"} & set(asdict(r))
    assert counted["enwiki"].to_user_pages == 2  # a user page, and an unknown wiki's prefixed page

    on_user = eventstream.tagged_changes(
        ev(CODFW, 6, 1, ns=2, added=[TAGGED]), True, NAMES, counted
    )
    assert on_user == [] and counted["enwiki"].on_user_pages == 1
    project = eventstream.tagged_changes(ev(CODFW, 7, 1, ns=4, added=[TAGGED]), None, NAMES, {})
    assert project[0].title is None and project[0].page_id == 77
    other = ev(CODFW, 8, 1, added=[TAGGED], db="wikidatawiki")
    assert eventstream.tagged_changes(other, None, NAMES, {}) == []
    no_ns = ev(CODFW, 9, 1, added=[TAGGED])
    no_ns["page_namespace"] = None
    c2: dict = {}
    assert eventstream.tagged_changes(no_ns, None, NAMES, c2) == []
    assert c2["enwiki"].namespace_unknown == 1


def test_first_replay_ends_when_both_topics_pass_the_end() -> None:
    events = [
        ev(EQIAD, 10, 5, added=[TAGGED]),
        ev(EQIAD, 11, 150),  # the sparse topic runs ahead: it passes the end first
        ev(CODFW, 100, 1, added=[TAGGED], bot=True),
        ev(EQIAD, 12, 160, added=[TAGGED]),  # past the end: not kept
        ev(CODFW, 101, 50, ns=3, added=[TAGGED]),
        ev(CODFW, 102, 99, removed=[TAGGED]),
        ev(CODFW, 103, 101, added=[TAGGED]),  # past the end
        ev(CODFW, 104, 102, added=[TAGGED]),  # never read
    ]
    op = Opener([io.BytesIO(sse(events))])
    res = run(op)
    assert res.complete and res.connections == 1
    first_hdr = {h["topic"]: h["timestamp"] for h in op.headers[0]}
    since = (T0 + timedelta(minutes=110) - streamjob.FIRST_SINCE).timestamp() * 1000
    assert set(first_hdr.values()) == {int(since)}
    assert [(r.topic, r.offset, r.action) for r in res.rows] == [
        (EQIAD, 10, "added"),
        (CODFW, 100, "added"),
        (CODFW, 102, "removed"),
    ]
    assert res.topics[CODFW].last == Position(102, dt(99))
    assert res.topics[EQIAD].last == Position(10, dt(5))
    assert res.counted["enwiki"].on_user_pages == 1
    assert res.counts["events"] == 4  # 10, 100, 101, 102


def test_reconnect_resumes_each_topic_and_drops_repeats() -> None:
    part1 = sse([ev(CODFW, 100, 1, added=[TAGGED]), ev(CODFW, 101, 2)])
    part2 = sse(
        [
            ev(CODFW, 100, 1, added=[TAGGED]),  # a repeat: dropped
            ev(CODFW, 101, 2),
            ev(CODFW, 102, 3, added=[TAGGED]),
            ev(EQIAD, 7, 200),
            ev(CODFW, 103, 200),
        ]
    )
    op = Opener([Breaks(part1), io.BytesIO(part2)])
    res = run(op)
    assert res.reconnects == 1 and res.connections == 2
    assert [r.offset for r in res.rows] == [100, 102]
    assert res.counts["repeats_dropped"] == 2
    second = {h["topic"]: h["timestamp"] for h in op.headers[1]}
    back = (T0 + timedelta(minutes=2) - streamjob.RESUME_BACK).timestamp() * 1000
    assert second[CODFW] == int(back)


def test_gap_is_recorded_from_the_stored_position() -> None:
    pos = {CODFW: Position(100, dt(1)), EQIAD: Position(5, dt(1))}
    events = [ev(CODFW, 150, 30), ev(EQIAD, 6, 200), ev(CODFW, 151, 200)]
    res = run(Opener([io.BytesIO(sse(events))]), positions=pos, first=False)
    [gap] = res.topics[CODFW].gaps
    assert gap["missing_offsets"] == 49 and gap["after_offset"] == 100
    assert res.topics[EQIAD].gaps == []
    assert res.topics[CODFW].first == Position(150, dt(30))


def test_a_quiet_topic_at_the_live_edge_is_done() -> None:
    later = (T0 + timedelta(minutes=100 + streamjob.IDLE_MINUTES + 1)).timestamp()
    events = [ev(CODFW, 100, 1), ev(CODFW, 101, 120), ev(CODFW, 102, 121)]
    res = run(Opener([io.BytesIO(sse(events))]), wall=lambda: later)
    assert res.topics[EQIAD].ended == "idle" and res.topics[CODFW].ended == "passed"
    assert res.complete


def test_cap_and_block_stop_cleanly() -> None:
    res = run(Opener([streamjob.CapReached("cap")]))
    assert res.stopped == "cap" and not res.complete
    assert {t.ended for t in res.topics.values()} == {"cap"}
    res = run(Opener([SourceBlocked("403")]))
    assert res.stopped == "blocked"
    many = [ConnectionError("x")] * 10
    res = run(Opener(many))
    assert res.stopped == "network" and res.reconnects == 6


def _store_with(tmp_path: Path, manifest: list[dict], topics: dict) -> Store:
    store = Store(tmp_path / "stream")
    store.root.mkdir(parents=True)
    if topics:
        store.state_path.write_text(json.dumps({"topics": topics}))
    store.manifest_path.write_text("".join(json.dumps(m) + "\n" for m in manifest))
    return store


def test_plan_caps(tmp_path: Path) -> None:
    now = datetime(2026, 12, 20, 7, 47, tzinfo=timezone.utc)
    p = streamjob.plan(Store(tmp_path / "none"), now)
    assert p.due and p.first and p.cap_bytes == streamjob.FIRST_CAP
    recent = {t: {"offset": 1, "dt": "2026-12-18T00:00:00Z"} for t in streamjob.TOPICS}
    assert not streamjob.plan(_store_with(tmp_path / "a", [], recent), now).due
    old = {t: {"offset": 1, "dt": "2026-12-17T07:00:00Z"} for t in streamjob.TOPICS}
    first = {"started": "2026-12-06T03:00:00Z", "bytes": 29 * streamjob.GB, "first_replay": True}
    p = streamjob.plan(_store_with(tmp_path / "b", [first], old), now)
    assert p.due and not p.first and p.cap_bytes == streamjob.RUN_CAP
    month = [{"started": f"2026-12-{d:02d}T08:00:00Z", "bytes": 20 * streamjob.GB} for d in (8, 11)]
    month += [{"started": "2026-12-14T08:00:00Z", "bytes": 50 * streamjob.GB}]
    p = streamjob.plan(_store_with(tmp_path / "c", month, old), now)
    assert p.due and p.cap_bytes == 10 * streamjob.GB
    month.append({"started": "2026-12-17T08:00:00Z", "bytes": int(9.5 * streamjob.GB)})
    p = streamjob.plan(_store_with(tmp_path / "d", month, old), now)
    assert not p.due and "cap" in p.reason
    one = {streamjob.TOPICS[1]: {"offset": 1, "dt": "2026-12-17T07:00:00Z"}}
    assert streamjob.plan(_store_with(tmp_path / "e", [], one), now).due


def test_window_is_written_once_with_coverage_and_state(tmp_path: Path) -> None:
    pos = {CODFW: Position(99, dt(0)), EQIAD: Position(5, dt(0))}
    events = [
        ev(CODFW, 100, 1, added=[TAGGED], bot=True),
        ev(CODFW, 103, 2, removed=[TAGGED]),
        ev(EQIAD, 6, 3, ns=2, added=[TAGGED]),
        ev(EQIAD, 7, 200),
        ev(CODFW, 104, 200),
    ]
    res = run(Opener([io.BytesIO(sse(events))]), positions=pos, first=False)
    store = Store(tmp_path / "stream")
    store.root.mkdir()
    entry = streamjob.write_window(store, res, T0 + timedelta(hours=3))
    path = store.root / entry["file"]
    assert path.stat().st_mode & 0o777 == 0o444
    t = pq.read_table(path)
    assert t.num_rows == 2 and [n for n, _ in streamjob.ROW_FIELDS] == t.column_names
    assert entry["rows_by_edition"] == {"enwiki": {"added": 1, "removed": 1}}
    assert entry["counted_not_listed"]["enwiki"]["on_user_pages"] == 1
    assert entry["bot_share"] == 0.5 and entry["complete"]
    cov = store.coverage_path.read_text().splitlines()
    assert cov[0].split(",") == list(streamjob.COVERAGE_FIELDS)
    assert any(",gap,101,102," in line for line in cov)
    state = store.state()
    assert state["topics"][CODFW] == {"offset": 103, "dt": dt(2)}
    assert state["first_replay_done"] and state["windows"] == 1
    with pytest.raises(FileExistsError):
        streamjob.write_window(store, res, T0)


def test_main_dry_run_and_checks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    names = tmp_path / "names.json"
    names.write_text(json.dumps({"user_namespaces": {"en.wikipedia.org": ["User"]}}))
    store = tmp_path / "drive" / "stream"
    assert streamjob.main(["run", "--store", str(store), "--names", str(names), "--dry-run"]) == 2
    store.parent.mkdir()
    assert streamjob.main(["run", "--store", str(store), "--names", str(names), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert '"first": true' in out and not store.exists()
    missing = str(tmp_path / "no.json")
    assert streamjob.main(["run", "--store", str(store), "--names", missing, "--dry-run"]) == 2
    assert streamjob.main(["status", "--store", str(store)]) == 0


def test_canary_events_move_the_position_and_make_no_gap() -> None:
    canary = ev(CODFW, 101, 2)
    canary["meta"]["domain"] = "canary"
    events = [ev(CODFW, 100, 1, added=[TAGGED]), canary, ev(CODFW, 102, 3), ev(EQIAD, 1, 200)]
    events.append(ev(CODFW, 103, 200))
    res = run(Opener([io.BytesIO(sse(events))]))
    assert res.topics[CODFW].gaps == [] and res.counts["canary_events"] == 1
    assert res.topics[CODFW].last == Position(102, dt(3)) and res.topics[CODFW].events == 2
    assert eventstream.read_event(json.dumps(canary)) == (None, None)
    kept, _ = eventstream.read_event(json.dumps(canary), keep_canary=True)
    assert kept is not None and "performer" not in kept
