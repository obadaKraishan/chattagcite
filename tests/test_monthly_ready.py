"""The monthly job's steps on a second night: what a stop, a cap or a kill leaves, and the
guard that ends a month already delivered (no request)."""

from __future__ import annotations

import gzip
import importlib.util
import io
import json
import os
import signal
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import ModuleType

import pyarrow.parquet as pq
import pytest

from chattagcite import backfill, changetag, http, monthly, privacy, release
from chattagcite.http import BudgetExceeded

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def script(name: str, folder: Path = SCRIPTS) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"loaded_{name}", folder / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# -- the December guard and the delivery record ------------------------------------------------


def test_a_month_already_delivered_ends_at_once(tmp_path: Path, monkeypatch, capsys) -> None:
    path = tmp_path / "deliveries.jsonl"
    path.write_text(
        json.dumps({"version": "0.1.0", "run": "20261201", "state": "published"}) + "\n"
    )
    monkeypatch.setattr(monthly, "DELIVERIES", path)
    called: list = []
    monkeypatch.setattr(monthly.subprocess, "Popen", lambda *a, **k: called.append(a))
    assert monthly.main(["delivered", "--today", "2026-12-07"]) == 0
    line = capsys.readouterr().out.strip()
    assert line == "the run 20261201 is already in 0.1.0 (published): nothing to do"
    assert monthly.main(["delivered", "--today", "2026-12-12", "--dry-run"]) == 0
    assert capsys.readouterr().out.strip().endswith("(published): nothing would run")
    # January is not delivered yet: no line, exit 1, and the run goes on
    assert monthly.main(["delivered", "--today", "2027-01-04"]) == 1
    assert capsys.readouterr().out == ""
    assert monthly.main(["record-delivery", "--today", "2027-01-04", "--version", "0.1.1",
                         "--pr", "7"]) == 0  # fmt: skip
    capsys.readouterr()
    assert monthly.main(["delivered", "--today", "2027-01-05"]) == 0
    assert "0.1.1 (draft pull request #7)" in capsys.readouterr().out
    assert not called
    assert [json.loads(x)["run"] for x in path.read_text().splitlines()] == [
        "20261201",
        "20270101",
    ]


def test_caps_come_from_the_environment(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(monthly, "STATE_DIR", tmp_path)
    assert monthly.caps_from({}) == monthly.Caps()
    c = monthly.caps_from(
        {
            "CHATTAGCITE_DUMPS_GB": "1",
            "CHATTAGCITE_CHANGE_TAG_GB": "0.5",
            "CHATTAGCITE_ACTION_CALLS": "800",
            "CHATTAGCITE_ANALYTICS_CALLS": "400",
        }
    )
    todo = {s.name: s for s in monthly.steps("20261201", "i.json", "S", "0.1.1", "E", caps=c)}
    snap = todo["snapshot"].argv
    assert snap[snap.index("--max-gb") + 1] == "1.0"
    assert dict(todo["history"].env)["CHATTAGCITE_BUDGET"] == "800"
    assert dict(todo["views"].env)["CHATTAGCITE_BUDGET"] == "400"
    assert dict(todo["filter change_tag"].env)["CHATTAGCITE_CHANGE_TAG_GB"] == "0.5"
    pages = todo["page lookups"].argv
    assert pages[pages.index("--max-action-calls") + 1] == "800"
    # the filter's definitions and the rules count their calls from the month's start
    assert todo["filter defs"].argv[-2:] == ("--since", "S")
    assert dict(todo["edition rules"].env) == {
        "CHATTAGCITE_SINCE": "S",
        "CHATTAGCITE_BUDGET": "800",
    }
    assert todo["views plan"].argv[-2:] == ("--end", "E")


def test_views_end_from_the_environment(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(monthly, "STATE_DIR", tmp_path)
    monkeypatch.setattr(monthly, "last_editions", lambda: ["enwiki"])
    monkeypatch.setenv("CHATTAGCITE_VIEWS_END", "20261204")
    idx = tmp_path / "index.json"
    files = {"f-20261201-x.sql.gz": {}}
    jobs = {j: {"status": "done", "files": files} for j in
            ("externallinkstable", "pagetable", "changetagstable")}  # fmt: skip
    idx.write_text(json.dumps({"wikis": {"enwiki": {"jobs": jobs}}}))
    args = ["run", "--index", str(idx), "--today", "2026-12-06", "--version", "0.1.1-rehearsal",
            "--since", "S", "--dry-run"]  # fmt: skip
    assert monthly.main(args) == 0
    out = capsys.readouterr().out
    assert "views plan:  scripts/s3_pageviews.py plan --end 20261204" in out
    assert "--version 0.1.1-rehearsal" in out


def test_a_signal_stops_the_step_and_is_recorded(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(monthly, "STATE_DIR", tmp_path)
    todo = monthly.steps("20270101", "i.json", "S", "0.1.1", "E")

    def killed_in_history(step: monthly.Step) -> int:
        if step.name == "history":
            raise SystemExit(143)
        return 0

    state = monthly.load_state("20270101")
    with pytest.raises(SystemExit):
        monthly.run_steps(todo, state, runner=killed_in_history)
    saved = json.loads(monthly.state_path("20270101").read_text())
    assert saved["stops"] == [
        {
            "step": "history",
            "code": 143,
            "at": saved["stops"][0]["at"],
            "why": "stopped by a signal",
        }
    ]
    assert "history plan" in saved["done"] and "history" not in saved["done"]
    ran: list[str] = []
    code, _ = monthly.run_steps(
        todo, monthly.load_state("20270101"), runner=lambda s: ran.append(s.name) or 0
    )
    assert code == 0 and ran[0] == "history"  # finished steps are not run again


def test_the_default_runner_passes_a_signal_to_its_step(tmp_path: Path, monkeypatch) -> None:
    import threading
    import time

    monkeypatch.setattr(monthly, "STATE_DIR", tmp_path)
    marker = tmp_path / "closed"
    ready = tmp_path / "ready"
    child = (
        "import signal, sys, time, pathlib\n"
        "def h(*a):\n"
        f"    pathlib.Path({str(marker)!r}).write_text('closed'); sys.exit(143)\n"
        "signal.signal(signal.SIGTERM, h)\n"
        f"pathlib.Path({str(ready)!r}).write_text('ready')\n"
        "time.sleep(30)\n"
    )
    step = monthly.Step("history", (sys.executable, "-c", child), "none")

    def signal_once_ready() -> None:
        for _ in range(200):
            if ready.exists():
                break
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGTERM)  # while the runner waits for its step

    threading.Thread(target=signal_once_ready, daemon=True).start()
    http.exit_cleanly_on_term()
    t0 = time.monotonic()
    with pytest.raises(SystemExit):
        monthly.run_steps([step], monthly.load_state("20270101"))
    assert marker.read_text() == "closed" and time.monotonic() - t0 < 20
    saved = json.loads(monthly.state_path("20270101").read_text())
    assert saved["stops"][0]["why"] == "stopped by a signal"


def test_exit_cleanly_on_term_once() -> None:
    http.exit_cleanly_on_term()
    with pytest.raises(SystemExit) as e:
        os.kill(os.getpid(), signal.SIGTERM)
        signal.pause() if hasattr(signal, "pause") else None  # pragma: no cover
    assert e.value.code == 143
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_IGN  # a second one is ignored


# -- the snapshot -------------------------------------------------------------------------------


def test_manifest_without_its_cut_last_line(tmp_path: Path) -> None:
    p = tmp_path / "m.jsonl"
    p.write_text('{"a": 1}\n{"a": 2}\n{"a": ')
    assert backfill.read_manifest(p) == [{"a": 1}, {"a": 2}]
    p.write_text('{"a": 1}\n{"a": \n{"a": 3}\n')
    with pytest.raises(json.JSONDecodeError):
        backfill.read_manifest(p)


def test_a_file_written_before_its_manifest_line_is_kept(tmp_path: Path) -> None:
    row = {"wiki": "zzwiki", "run": "20261201", "el_id": 1, "page_id": 2, "url": "u", "host": "h",
           "tags": "chatgpt", "placement": "q", "wrapper": "", "exact_case": True}  # fmt: skip
    dest = tmp_path / "zzwiki.parquet"
    backfill.write_parquet_once([row], dest)
    mtime = dest.stat().st_mtime_ns
    backfill.write_parquet_once([row], dest)  # the same rows: kept as it is
    assert dest.stat().st_mtime_ns == mtime
    with pytest.raises(FileExistsError):
        backfill.write_parquet_once([{**row, "el_id": 9}], dest)
    assert pq.read_table(dest).num_rows == 1


def test_the_snapshot_step_is_not_done_while_wikis_are_left(tmp_path: Path, monkeypatch) -> None:
    plan = tmp_path / "plan.csv"
    plan.write_text("wiki,run,est_bytes\naawiki,20261201,10\nbbwiki,20261201,20\n")
    out = tmp_path / "raw"
    backfill.append_manifest(
        out / "20261201" / "manifest.jsonl", {"wiki": "aawiki", "status": "ok"}
    )
    monkeypatch.setattr(backfill, "stream_run", lambda *a, **k: [])
    args = ["stream", "--run", "20261201", "--wikis", "all", "--plan", str(plan), "--out",
            str(out), "--log", str(tmp_path / "log.csv")]  # fmt: skip
    assert backfill.main(args) == 3
    backfill.append_manifest(
        out / "20261201" / "manifest.jsonl", {"wiki": "bbwiki", "status": "no_file"}
    )
    assert backfill.main(args) == 0


# -- the filter ---------------------------------------------------------------------------------


class FakeLog:
    """The abuse log's API: hits newer than ``aflstart``, two a page."""

    def __init__(self, hits: list[dict]) -> None:
        self.hits = hits
        self.calls: list[dict] = []

    def action(self, host: str, params: dict) -> dict:
        self.calls.append(dict(params))
        start = params.get("aflstart", "")
        rows = [h for h in self.hits if h["timestamp"] >= start]
        i = int(params.get("aflcontinue", 0))
        page = rows[i : i + 2]
        out: dict = {"query": {"abuselog": page}}
        if i + 2 < len(rows):
            out["continue"] = {"aflcontinue": str(i + 2)}
        return out


def test_the_filter_log_only_adds_new_hits(tmp_path: Path, monkeypatch) -> None:
    s2 = script("s2_filter1346")
    monkeypatch.setattr(s2, "OUT", tmp_path)
    hits = [{"id": i, "filter_id": "1346", "revid": 100 + i, "timestamp": f"2025-07-0{i}T00:00:00Z",
             "action": "edit", "result": "tag", "hidden": False, "user": "never kept"}
            for i in range(1, 6)]  # fmt: skip
    log = FakeLog(hits)
    s2.gap(log)
    kept = backfill.read_manifest(tmp_path / "abuselog.jsonl")
    assert [h["id"] for h in kept] == [1, 2, 3, 4, 5] and all("user" not in h for h in kept)
    log = FakeLog([*hits, {**hits[0], "id": 6, "timestamp": "2025-07-09T00:00:00Z"}])
    s2.gap(log)  # from the last hit on: one call, one new hit
    assert len(log.calls) == 1 and log.calls[0]["aflstart"] == "2025-07-05T00:00:00Z"
    assert [h["id"] for h in backfill.read_manifest(tmp_path / "abuselog.jsonl")] == [
        1,
        2,
        3,
        4,
        5,
        6,
    ]
    s2.gap(FakeLog(hits))  # nothing new: nothing written
    assert len(backfill.read_manifest(tmp_path / "abuselog.jsonl")) == 6


def test_a_prefix_of_change_tag_keeps_the_rows_read(tmp_path: Path) -> None:
    s2 = script("s2_filter1346")
    ct_sql = script("test_changetag", Path(__file__).parent).CT_SQL

    whole = gzip.compress(ct_sql)
    stats = changetag.TagStats()
    rows = list(changetag.filter_tag(s2.Prefix(io.BytesIO(whole), len(whole) - 20), 12, stats))
    assert stats.compressed_bytes == len(whole) - 20
    full = list(changetag.filter_tag(io.BytesIO(whole), 12, changetag.TagStats()))
    assert {r.ct_id for r in rows} <= {r.ct_id for r in full}


def test_tag_display_names_lose_their_user_links() -> None:
    text = 'by [[User:Some One|Some]], <a href="/wiki/User_talk:X">X</a>, [[Wikipedia:Bots|b]]'
    out = privacy.redact_user_links(text)
    assert "Some" not in out and "X<" not in out and "[[Wikipedia:Bots|b]]" in out
    assert out.count(privacy.REDACTED) == 2


# -- history, views, numbers -------------------------------------------------------------------


def test_history_says_when_its_budget_stopped_it(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    h = script("s3_history")
    h.OUT.mkdir(parents=True)
    job = {"wiki": "zzwiki", "page_id": 1, "host": "zz.wikipedia.org", "priority": 0,
           "exists": True, "tasks": [{"key": "k", "gone": False}]}  # fmt: skip
    h.PLAN.write_text(json.dumps(job) + "\n")

    class NoClient:
        def __init__(self, *a, **k) -> None:
            pass

        def used(self):
            return (0, 0)

    def over(*a, **k):
        raise BudgetExceeded("over")

    monkeypatch.setattr(h, "Client", NoClient)
    monkeypatch.setattr(h.linkhistory, "Task", lambda **k: k)
    monkeypatch.setattr(h.linkhistory, "run_page", over)
    monkeypatch.setattr(sys, "argv", ["s3_history.py", "run"])
    assert h.main() == 3
    assert not h.RESULTS.exists()  # the page is done next time, not written now


def test_views_say_when_their_budget_stopped_them(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    v = script("s3_pageviews")
    v.OUT.mkdir(parents=True)
    job = {"wiki": "zzwiki", "page_id": 1, "project": "zz.wikipedia", "title": "T",
           "start": "20260101", "end": "20261204"}  # fmt: skip
    v.PLAN.write_text(json.dumps(job) + "\n")

    class Over:
        def __init__(self, *a, **k) -> None:
            pass

        def get_json(self, url: str):
            raise BudgetExceeded("over")

    monkeypatch.setattr(v, "Client", Over)
    monkeypatch.setattr(sys, "argv", ["s3_pageviews.py", "run"])
    assert v.main() == 3


def test_numbers_dates_come_from_the_data(tmp_path: Path, monkeypatch) -> None:
    n = script("s4_numbers")
    hist = tmp_path / "results.jsonl"
    hist.write_text(
        "\n".join(
            json.dumps(x)
            for x in (
                {"wiki": "enwiki", "page_id": 1, "at": "2026-12-06T01:00:00Z"},
                {"wiki": "enwiki", "page_id": 2, "at": "2027-01-04T10:00:00Z"},
                {"wiki": "dewiki", "page_id": 3, "at": "2027-01-04T10:00:00Z"},
            )
        )
        + "\n"
    )
    got = n.history_read(hist)
    assert got == {1: n.HISTORY_READ_S3, 2: datetime(2027, 1, 4, tzinfo=timezone.utc)}
    assert n.after_months(datetime(2026, 12, 1, tzinfo=timezone.utc)) == ("2026-04", "2026-11")
    assert n.after_months(datetime(2027, 1, 1, tzinfo=timezone.utc)) == ("2026-04", "2026-12")


def test_the_rules_step_counts_from_the_months_start(monkeypatch) -> None:
    monkeypatch.setenv("CHATTAGCITE_SINCE", "2027-01-04T08:47:00Z")
    monkeypatch.setenv("CHATTAGCITE_BUDGET", "25000")
    r = script("s3_edition_rules")
    assert (r.SINCE, r.BUDGET) == ("2027-01-04T08:47:00Z", 25000)


# -- the release -------------------------------------------------------------------------------


def test_a_pack_built_before_a_stop_is_checked_not_built_again(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    build = script("test_release", Path(__file__).parent).build

    pack = build(tmp_path, "0.0.1")
    release.facts_path(pack).write_text("{}")
    monkeypatch.setattr("chattagcite.card.gather_facts", lambda: pytest.fail("built again"))
    code = release.main(["build", "--version", "0.0.1", "--out", str(pack.parent)])
    assert "is built already: checking it" in capsys.readouterr().out
    assert code in (0, 1)


def test_a_stopped_build_is_moved_aside(tmp_path: Path, monkeypatch) -> None:
    test_release = script("test_release", Path(__file__).parent)

    tdir = tmp_path / "tables"
    test_release.write_tables(tdir)
    out = tmp_path / "release"
    (out / "0.0.2.part").mkdir(parents=True)  # what a killed build leaves
    monkeypatch.setattr("chattagcite.card.gather_facts", test_release.facts)
    monkeypatch.setattr(release, "hidden_names", lambda *a: test_release.NAMES)
    release.main(["build", "--version", "0.0.2", "--tables", str(tdir), "--out", str(out)])
    assert (out / "0.0.2" / "manifest.json").exists() and release.facts_path(out / "0.0.2").exists()
    assert not (out / "0.0.2.part").exists()
    assert len(list((out / "superseded").glob("0.0.2.part-*"))) == 1


def test_dates_are_utc_days() -> None:
    assert monthly.run_of(date(2026, 12, 7)) == "20261201"
