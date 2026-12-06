"""The monthly job's plan and steps, on an invented dumps index (no request)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from chattagcite import monthly


def index(run: str, wikis: dict[str, bool], en_jobs: bool = True) -> dict:
    def job(done: bool, name: str) -> dict:
        return {
            "status": "done" if done else "in-progress",
            "files": {f"{name}-{run}-x.sql.gz": {}},
        }

    out = {w: {"jobs": {"externallinkstable": job(ok, w)}} for w, ok in wikis.items()}
    out.setdefault("enwiki", {"jobs": {}})
    out["enwiki"]["jobs"].update(
        pagetable=job(en_jobs, "enwiki"), changetagstable=job(en_jobs, "enwiki")
    )
    return {"wikis": out}


def test_readiness_needs_every_edition_and_english_tables() -> None:
    eds = ["enwiki", "zzwiki"]
    r = monthly.readiness(
        index("20270101", {"enwiki": True, "zzwiki": True}), eds, date(2027, 1, 4)
    )
    assert r.ready and r.run == "20270101" and not r.late
    r = monthly.readiness(
        index("20270101", {"enwiki": True, "zzwiki": False}), eds, date(2027, 1, 12)
    )
    assert not r.ready and r.not_done == ["zzwiki"] and r.late
    r = monthly.readiness(
        index("20270101", {"enwiki": True, "zzwiki": True}, False), eds, date(2027, 1, 5)
    )
    assert not r.ready and r.english["changetagstable"] == "not done"
    old = monthly.readiness(
        index("20261201", {"enwiki": True, "zzwiki": True}), eds, date(2027, 1, 5)
    )
    assert not old.ready  # last month's files are not this month's


def test_steps_resume_at_the_step_that_stopped(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(monthly, "STATE_DIR", tmp_path)
    todo = monthly.steps("20270101", "idx.json", "2027-01-04T08:47:00Z", "0.1.1", "20270103")
    names = [s.name for s in todo]
    assert names[0] == "snapshot plan" and names[-1] == "release"
    assert all("--force" not in s.argv for s in todo)
    hist = next(s for s in todo if s.name == "history")
    assert dict(hist.env)["CHATTAGCITE_BUDGET"] == str(monthly.ACTION_CALLS)
    ran: list[str] = []

    def fails_at_views(step: monthly.Step) -> int:
        ran.append(step.name)
        return 3 if step.name == "views" else 0

    state = monthly.load_state("20270101")
    code, stopped = monthly.run_steps(todo, state, runner=fails_at_views)
    assert (code, stopped) == (2, "views") and ran[-1] == "views"
    saved = json.loads(monthly.state_path("20270101").read_text())
    assert "views" not in saved["done"] and saved["stops"][0]["step"] == "views"
    ran.clear()
    code, stopped = monthly.run_steps(
        todo, monthly.load_state("20270101"), runner=lambda s: ran.append(s.name) or 0
    )
    assert code == 0 and ran[0] == "views" and ran[-1] == "release"


def test_dry_run_sends_nothing(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(monthly, "STATE_DIR", tmp_path)
    monkeypatch.setattr(monthly, "last_editions", lambda: ["enwiki"])
    idx = tmp_path / "index.json"
    idx.write_text(json.dumps(index("20270101", {"enwiki": True})))
    called = []
    monkeypatch.setattr(monthly.subprocess, "run", lambda *a, **k: called.append(a))
    args = [
        "run",
        "--index",
        str(idx),
        "--today",
        "2027-01-04",
        "--version",
        "0.1.1",
        "--since",
        "2027-01-04T08:47:00Z",
        "--dry-run",
    ]
    assert monthly.main(args) == 0
    out = capsys.readouterr().out
    assert "[to do] snapshot:" in out and "release" in out and not called
    assert monthly.main(["plan", "--index", str(idx), "--today", "2027-01-04"]) == 0
    not_yet = tmp_path / "late.json"
    not_yet.write_text(json.dumps(index("20261201", {"enwiki": True})))
    assert monthly.main(["plan", "--index", str(not_yet), "--today", "2027-01-04"]) == 1


@pytest.mark.parametrize("day", [date(2027, 1, 4), date(2027, 2, 9)])
def test_run_of(day: date) -> None:
    assert monthly.run_of(day) == day.strftime("%Y%m01")
