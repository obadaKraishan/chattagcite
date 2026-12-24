"""The monthly update: the new dump's tagged links, English edit filter 1346's new month, the
history of new and gone article links, the new days of page views, the edition rules, the
tables, the card's numbers and a release pack, built and checked locally.

    python -m chattagcite.monthly delivered [--today YYYY-MM-DD]             # no request
    python -m chattagcite.monthly plan --index FILE [--today YYYY-MM-DD]     # no request
    python -m chattagcite.monthly run --index FILE --version X.Y.Z --since ISO [--dry-run]
    python -m chattagcite.monthly record-delivery --version X.Y.Z --pr N [--today YYYY-MM-DD]
    python -m chattagcite.monthly withdraw --version X.Y.Z --pr N --reason TEXT [--from-step NAME]

**Once a month.** ``delivered`` answers first, before any check or request: when this month's
run is already in a version on the Hub (published, or a draft pull request the job opened), it
says so in one line and the job ends there. ``data/release/deliveries.jsonl`` is that record:
one line per version, appended by the maintainer for a version published by hand and by the
job (``record-delivery``) once its draft pull request is open and checked.

**A draft closed without a merge** is taken back with ``withdraw`` (no request: it cannot see the
pull request, so it is only for one that was closed and not merged). It moves the version's files
into ``data/release/superseded/``, puts the month's steps back to "to do" from ``--from-step`` on
(by default the last tables, so everything is built again from what is stored) and adds a line
``"state": "withdrawn"`` to the record, in that order: until that last line is written the month
stays held, and a withdrawal that stopped in the middle can be run again. ``delivered`` then lets
the month run again, and a later delivery counts again. A pack is never sent for another month:
the release step names the run, the pack's facts keep it, and a pack built for another run stops
the step with the ``withdraw`` command in its message.

**When.** The run is the 1st of the current month (UTC). The month's work starts once every
edition of the last snapshot has its ``externallinks`` job of that run done, and English its
``page`` and ``change_tag`` jobs, by the dumps' ``index.json`` (one file, fetched by the job
script). Until then the job says "not ready"; from the 12th on it says so as a notice.

**What.** The steps below run in order (the bot marks of the month's new removals right after
the history, with the bot groups read again that month), each as its own process from the
repository, with the month's caps; each step's end is written to
``data/interim/monthly/<run>/state.json``, so a run that stopped (a cap, the network, the
computer asleep) goes on at that step the next night.
Every request goes through the project's client (shared lock, pacing, the Monday window, the
usage log); the dump downloads hold at most two connections. Pages already answered are not
asked again (``linkhistory.page_needs_work``, ``pageviews.series_done``).

**Caps** (set on 6 Dec 2026 from January's expected load, each with at least a 20% margin):
dumps 25 GB for the ``externallinks`` run (18.75 GB in December, about 18.95 GB expected) and
9 GB for English ``change_tag`` (6.6 GB, about 6.7 GB expected); Action API 25,000 calls (page
lookups, the filter's compares, the history, the bot marks, the rules: about 10,000 to 15,000
expected, the history's 2,000 pages at 4.2 to 6.8 calls each); Analytics 24,000
calls (one per article: about 17,250 expected). A step over its cap stops the run cleanly: it
exits non-zero, so the next night goes on with it. ``CHATTAGCITE_DUMPS_GB``,
``CHATTAGCITE_CHANGE_TAG_GB``, ``CHATTAGCITE_ACTION_CALLS`` and ``CHATTAGCITE_ANALYTICS_CALLS``
set other caps (a rehearsal's lower ones); ``CHATTAGCITE_VIEWS_END`` (YYYYMMDD, a rehearsal)
ends the views there instead of yesterday.

**Stopping.** A SIGTERM (``launchctl kill``) stops the step that runs: the step closes what it
holds (its stream's usage-log line is written), the stop is recorded in the state, and the next
start goes on at that step.

``--dry-run`` sends no request: it prints the plan and the steps with their commands and caps.
Exit codes: 0 done (or nothing to do), 1 not ready, 2 a step failed (the next night resumes);
``withdraw``: 0 withdrawn, 2 refused (nothing was written).
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import json
import os
import re
import signal
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from chattagcite.http import exit_cleanly_on_term

PY = sys.executable
TAG_ID_1346 = 713  # English filter 1346's edit tag (``change_tag_def``)
DUMPS_GB = 25.0
CHANGE_TAG_GB = 9.0
ACTION_CALLS = 25_000
ANALYTICS_CALLS = 24_000
LATE_DAY = 12
STATE_DIR = Path("data/interim/monthly")
EDITIONS = "data/interim/s1/editions.csv"
DELIVERIES = Path("data/release/deliveries.jsonl")
DRAFT = "draft pull request"  # a delivery the job made; a version published by hand: "published"
WITHDRAWN = "withdrawn"
REBUILD_FROM = "tables (final)"  # the first step that builds the version from what is stored


@dataclass(frozen=True)
class Caps:
    dumps_gb: float = DUMPS_GB
    change_tag_gb: float = CHANGE_TAG_GB
    action_calls: int = ACTION_CALLS
    analytics_calls: int = ANALYTICS_CALLS


def caps_from(environ: dict[str, str] | None = None) -> Caps:
    """The month's caps: the defaults above, or the ``CHATTAGCITE_*`` values (a rehearsal)."""
    env = os.environ if environ is None else environ

    def get(name: str, default: float) -> float:
        value = env.get(f"CHATTAGCITE_{name}", "")
        return float(value) if value else default

    return Caps(
        dumps_gb=get("DUMPS_GB", DUMPS_GB),
        change_tag_gb=get("CHANGE_TAG_GB", CHANGE_TAG_GB),
        action_calls=int(get("ACTION_CALLS", ACTION_CALLS)),
        analytics_calls=int(get("ANALYTICS_CALLS", ANALYTICS_CALLS)),
    )


@dataclass
class Readiness:
    run: str
    ready: bool
    late: bool
    editions: int
    not_done: list[str] = field(default_factory=list)
    english: dict[str, str] = field(default_factory=dict)


def run_of(today: date) -> str:
    return today.replace(day=1).strftime("%Y%m%d")


def _job_done(wiki: dict[str, Any], job: str, run: str) -> bool:
    j = (wiki.get("jobs") or {}).get(job) or {}
    files = list((j.get("files") or {}).keys())
    return j.get("status") == "done" and bool(files) and all(run in f for f in files)


def readiness(index: dict[str, Any], editions: list[str], today: date) -> Readiness:
    """Whether every edition's ``externallinks`` of this month's run is done, and English's
    ``page`` and ``change_tag``."""
    run = run_of(today)
    wikis = index.get("wikis", {})
    not_done = [w for w in editions if not _job_done(wikis.get(w, {}), "externallinkstable", run)]
    en = wikis.get("enwiki", {})
    english = {
        j: "done" if _job_done(en, j, run) else "not done" for j in ("pagetable", "changetagstable")
    }
    ready = not not_done and all(v == "done" for v in english.values())
    return Readiness(run, ready, today.day >= LATE_DAY, len(editions), sorted(not_done), english)


@dataclass(frozen=True)
class Step:
    name: str
    argv: tuple[str, ...]
    cap: str
    env: tuple[tuple[str, str], ...] = ()


def steps(
    run: str,
    index: str,
    since: str,
    version: str,
    yesterday: str,
    doi: str = "",
    caps: Caps | None = None,
) -> list[Step]:
    """The month's steps, in order, with their caps."""
    c = caps or Caps()
    mdir = STATE_DIR / run
    plan = str(mdir / "backfill_plan.csv")
    act = (("CHATTAGCITE_SINCE", since), ("CHATTAGCITE_BUDGET", str(c.action_calls)))
    ana = (("CHATTAGCITE_SINCE", since), ("CHATTAGCITE_BUDGET", str(c.analytics_calls)))
    filt = (
        ("CHATTAGCITE_RUN", run),
        ("CHATTAGCITE_INDEX", index),
        ("CHATTAGCITE_CHANGE_TAG_GB", f"{c.change_tag_gb:g}"),
    )
    m = (PY, "-m")
    s = (PY, "scripts/s2_filter1346.py")
    h = (PY, "scripts/s3_history.py")
    v = (PY, "scripts/s3_pageviews.py")
    tables = (*m, "chattagcite.tables", "build")
    return [
        Step(
            "snapshot plan",
            (
                *m,
                "chattagcite.backfill",
                "plan",
                "--index",
                index,
                "--editions",
                EDITIONS,
                "--out",
                plan,
            ),
            "one listing per edition",
        ),
        Step(
            "snapshot",
            (
                *m,
                "chattagcite.backfill",
                "stream",
                "--run",
                run,
                "--wikis",
                "all",
                "--plan",
                plan,
                "--out",
                "data/raw/backfill",
                "--workers",
                "2",
                "--max-gb",
                str(c.dumps_gb),
            ),
            f"{c.dumps_gb:g} GB, two connections",
        ),
        Step(
            "page lookups",
            (
                *m,
                "chattagcite.pages",
                "--raw",
                "data/raw/backfill",
                "--editions",
                EDITIONS,
                "--out",
                "data/interim/pages",
                "--since",
                since,
                "--max-action-calls",
                str(c.action_calls),
            ),
            "the month's Action calls",
        ),
        Step("filter defs", (*s, "defs", "--since", since), "one small file", filt),
        Step("filter log", (*s, "gap", "--since", since), "the month's Action calls", filt),
        Step(
            "filter change_tag",
            (*s, "stream", "--tag-id", str(TAG_ID_1346), "--since", since),
            f"{c.change_tag_gb:g} GB",
            filt,
        ),
        Step(
            "filter compare",
            (*s, "compare", "--since", since, "--max-action-calls", str(c.action_calls)),
            "the month's Action calls",
            filt,
        ),
        Step("tables (snapshot)", tables, "no request"),
        Step("history plan", (*h, "plan"), "no request"),
        Step("history", (*h, "run"), f"{c.action_calls:,} Action calls in all", act),
        Step(
            "bot marks",
            (
                *m,
                "chattagcite.botmark",
                "run",
                "--since",
                since,
                "--max-action-calls",
                str(c.action_calls),
            ),
            "the month's Action calls (the bot groups read again)",
        ),
        Step("tables (history)", tables, "no request"),
        Step("views plan", (*v, "plan", "--end", yesterday), "no request"),
        Step("views", (*v, "run"), f"{c.analytics_calls:,} Analytics calls", ana),
        Step(
            "edition rules",
            (PY, "scripts/s3_edition_rules.py", "--top", "20"),
            "the month's Action calls",
            act,
        ),
        Step("tables (final)", tables, "no request"),
        Step(
            "validate", (*m, "chattagcite.tables", "validate", "data/interim/tables"), "no request"
        ),
        Step("numbers", (PY, "scripts/s4_numbers.py"), "no request"),
        Step(
            "cover",
            (*m, "chattagcite.cover", "--last", f"{run[:4]}-{run[4:6]}-{run[6:]}"),
            "no request",
        ),
        Step(
            "release",
            (
                *m,
                "chattagcite.release",
                "build",
                "--version",
                version,
                "--final",
                "--repo-public",
                "--run",
                run,
                *(("--doi", doi) if doi else ()),
            ),
            "no request; release check included",
        ),
    ]


def state_path(run: str) -> Path:
    return STATE_DIR / run / "state.json"


def load_state(run: str) -> dict[str, Any]:
    p = state_path(run)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"run": run, "done": []}


def save_state(state: dict[str, Any]) -> None:
    p = state_path(state["run"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def run_steps(
    todo: list[Step], state: dict[str, Any], runner: Any = None, log: Any = None
) -> tuple[int, str]:
    """Run the steps not yet done, in order; stop at the first that fails. Returns (exit code,
    the step that stopped or "")."""

    def default(step: Step) -> int:
        env = {**os.environ, **dict(step.env)}
        proc = subprocess.Popen(step.argv, env=env, stdout=log, stderr=log)
        try:
            return proc.wait()
        except SystemExit:  # a SIGTERM: the step stops too (it closes what it holds) first
            with contextlib.suppress(ProcessLookupError):
                proc.send_signal(signal.SIGTERM)
            proc.wait()
            raise

    runner = runner or default
    for step in todo:
        if step.name in state["done"]:
            continue
        try:
            code = runner(step)
        except SystemExit:
            stop = {"step": step.name, "code": 143, "at": _now(), "why": "stopped by a signal"}
            state.setdefault("stops", []).append(stop)
            save_state(state)
            raise
        if code != 0:
            state.setdefault("stops", []).append({"step": step.name, "code": code, "at": _now()})
            save_state(state)
            return 2, step.name
        state["done"].append(step.name)
        save_state(state)
    return 0, ""


def delivered(run: str, path: Path | None = None) -> dict[str, Any] | None:
    """The record of the version that holds ``run``, if one was published or delivered. A run
    whose last entry is withdrawn is held by none: it can run again."""
    from chattagcite.backfill import read_manifest

    found = None
    for e in read_manifest(path or DELIVERIES):
        if e.get("run") == run:
            found = e
    return None if found is None or found.get("state") == WITHDRAWN else found


def record_delivery(
    version: str, run: str, pr: int, path: Path | None = None, at: str = ""
) -> dict[str, Any]:
    """Append the record of a draft pull request the job opened (and checked) for ``run``."""
    from chattagcite.backfill import append_manifest

    entry = {
        "version": version,
        "run": run,
        "state": DRAFT,
        "pr": pr,
        "recorded": at or _now(),
    }
    append_manifest(path or DELIVERIES, entry)
    return entry


def last_entry(version: str, path: Path | None = None) -> dict[str, Any] | None:
    """The record's last line for ``version``."""
    from chattagcite.backfill import read_manifest

    entries = [e for e in read_manifest(path or DELIVERIES) if e.get("version") == version]
    return entries[-1] if entries else None


def withdraw_words(version: str, pr: int) -> str:
    """The command that takes a delivery back, as the job's messages give it."""
    return f"python -m chattagcite.monthly withdraw --version {version} --pr {pr} --reason TEXT"


def step_names() -> list[str]:
    return [s.name for s in steps("", "", "", "", "")]


def _numbers(version: Any) -> tuple[int, ...]:
    """0.1.10 comes after 0.1.9; a name that is not MAJOR.MINOR.PATCH comes before both."""
    v = str(version)
    return tuple(map(int, v.split("."))) if re.fullmatch(r"\d+\.\d+\.\d+", v) else ()


def withdraw_refusal(version: str, pr: int, reason: str, from_step: str) -> str:
    """Why this withdrawal is refused, or "": only the job's own draft with that number, the
    last thing the record says of the version, can be taken back."""
    from chattagcite.backfill import read_manifest

    if from_step not in step_names():
        return f"{from_step!r} is not a step of the month. The steps: {', '.join(step_names())}."
    if not reason.strip():
        return "a withdrawal needs a reason."
    e = last_entry(version)
    if e is None:
        return f"{DELIVERIES} has no delivery of {version}."
    if e.get("state") == WITHDRAWN:
        when = e.get("recorded")
        return f"{version} (pull request #{e.get('pr')}) is withdrawn already ({when})."
    if e.get("state") != DRAFT:
        return f"{version} is recorded as {e.get('state')!r}, not as a draft the job opened."
    if e.get("pr") != pr:
        return f"the last delivery of {version} is pull request #{e.get('pr')}, not #{pr}."
    later = [x["version"] for x in read_manifest(DELIVERIES)
             if _numbers(x.get("version")) > _numbers(version)]  # fmt: skip
    if later:
        return (
            f"the record holds a later version, {later[-1]}: the dataset has moved past {version}, "
            "whose pack may be the one that was merged."
        )
    return ""


def move_aside(version: str, stamp: str) -> list[tuple[Path, Path]]:
    """Move what the version left in the release folder into its ``superseded/`` (kept, never
    deleted). The pack goes last: after a stop in between, a pack without its facts makes the
    next build stop, where facts without their pack would be overwritten."""
    release = DELIVERIES.parent
    moved = []
    for suffix in ("-kaggle", ".usage.json", ".facts.json", ""):
        here = release / f"{version}{suffix}"
        if not here.exists():
            continue
        there = release / "superseded" / f"{version}-withdrawn-{stamp}{suffix}"
        if there.exists():
            raise FileExistsError(f"{there} exists; nothing is written over")
        there.parent.mkdir(parents=True, exist_ok=True)
        here.rename(there)
        moved.append((here, there))
    return moved


def reopen_steps(run: str, from_step: str) -> list[str]:
    """Put the month's steps back to "to do", from ``from_step`` on; the steps now to do."""
    names = step_names()
    again = names[names.index(from_step) :]
    state = load_state(run)
    left = [n for n in state["done"] if n not in again]
    if left != state["done"]:
        state["done"] = left
        save_state(state)
    return [n for n in names if n not in left]


def record_withdrawal(version: str, run: str, pr: int, reason: str) -> dict[str, Any]:
    from chattagcite.backfill import append_manifest

    entry = {
        "version": version,
        "run": run,
        "pr": pr,
        "state": WITHDRAWN,
        "reason": reason.strip(),
        "recorded": _now(),
    }
    append_manifest(DELIVERIES, entry)
    return entry


def after_withdrawal(version: str, run: str, pr: int, first: str, today: date) -> str:
    """What the job does next, in one line."""
    if run != run_of(today):
        return f"the month of {run} is over; the next monthly run builds {version} and carries it."
    if today.day >= LATE_DAY:
        return (
            f"the month's last start is the one of the {LATE_DAY}th; after it, the next month's "
            f"run builds {version} and carries this month too."
        )
    return (
        f"the next start (days 4 to {LATE_DAY}) goes on at '{first}', builds {version} again and "
        f"opens a new draft pull request. While #{pr} is still open, it stops at "
        "'open pull request' instead."
    )


def withdraw(version: str, pr: int, reason: str, from_step: str) -> int:
    """Take back the delivery of a draft pull request that was closed without a merge: the files
    moved, the steps put back, the record's line, in that order (the module's docstring)."""
    why = withdraw_refusal(version, pr, reason, from_step)
    if why:
        print(f"refused: {why} Nothing was written.")
        return 2
    now = _clock()
    run = (last_entry(version) or {})["run"]
    moved = move_aside(version, now.strftime("%Y%m%dT%H%M%SZ"))
    for here, there in moved:
        print(f"moved: {here} -> {there}")
    if not moved:
        print(f"moved: nothing ({DELIVERIES.parent} holds no file of {version})")
    todo = reopen_steps(run, from_step)
    print(f"to do again for the run {run}: {', '.join(todo)}")
    record_withdrawal(version, run, pr, reason)
    print(f"recorded: {version} (run {run}, pull request #{pr}) is withdrawn")
    print(f"next: {after_withdrawal(version, run, pr, todo[0], now.date())}")
    print(
        f"Only for a pull request closed without a merge: if #{pr} was merged, move the files "
        f"back and take the last line out of {DELIVERIES}."
    )
    return 0


def usage_against_caps(
    starts: list[str], caps: Caps, log: Path = Path("data/usage_log.csv"), until: str = ""
) -> dict[str, Any]:
    """Each cap's use, from the usage log: the month's run in all (from its first start) and its
    busiest night (each night's caps count from that night's start). The draft pull request
    gives them, so a session raises a cap before it binds: the Analytics calls grow with the
    links still present, the dumps with the wikis."""
    starts = sorted(starts)
    nights: list[dict[str, float]] = [
        {"externallinks_gb": 0.0, "change_tag_gb": 0.0, "action_calls": 0, "analytics_calls": 0}
        for _ in starts
    ]
    if starts and log.exists():
        with log.open(newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                t = r["time"]
                if t < starts[0] or (until and t >= until):
                    continue
                n = nights[max(i for i, s in enumerate(starts) if s <= t)]
                if r["kind"] == "action":
                    n["action_calls"] += 1
                elif r["kind"] == "analytics":
                    n["analytics_calls"] += 1
                elif r["kind"] == "dumps" and "-externallinks.sql" in r["path"]:
                    n["externallinks_gb"] += int(r["bytes"] or 0) / 1e9
                elif r["kind"] == "dumps" and "-change_tag.sql" in r["path"]:
                    n["change_tag_gb"] += int(r["bytes"] or 0) / 1e9
    limit = {
        "externallinks_gb": caps.dumps_gb,
        "change_tag_gb": caps.change_tag_gb,
        "action_calls": caps.action_calls,
        "analytics_calls": caps.analytics_calls,
    }
    out: dict[str, Any] = {"nights": len(starts), "first_start": starts[0] if starts else ""}
    for key, cap in limit.items():
        total = sum(n[key] for n in nights)
        busiest = max((n[key] for n in nights), default=0)
        out[key] = {"used": round(total, 3), "busiest_night": round(busiest, 3), "cap": cap,
                    "busiest_night_share": round(busiest / cap, 3) if cap else None}  # fmt: skip
    return out


INDEX_URL = "https://dumps.wikimedia.org/index.json"


def fetch_index(out: Path) -> int:
    """One request for the dumps' index.json (about 14 MB), logged like every other."""
    from chattagcite.http import Client, Limits, now_utc

    limits = Limits(max_calls=3, max_bytes=60_000_000, max_file_bytes=60_000_000, kinds=("dumps",))
    client = Client("data/usage_log.csv", since=now_utc(), limits=limits)
    status, body, _ = client.fetch(INDEX_URL)
    if status != 200:
        print(f"index.json: HTTP {status}")
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(body)
    print(f"index.json: {len(body):,} bytes")
    return 0


def _clock() -> datetime:
    return datetime.now(timezone.utc)


def _now() -> str:
    return _clock().strftime("%Y-%m-%dT%H:%M:%SZ")


def last_editions() -> list[str]:
    """The editions of the newest snapshot read (its manifest's wikis)."""
    runs = sorted(Path("data/raw/backfill").glob("2*/manifest.jsonl"))
    if not runs:
        return []
    wikis = set()
    for line in runs[-1].read_text(encoding="utf-8").splitlines():
        if line.strip():
            e = json.loads(line)
            if e.get("wiki"):
                wikis.add(e["wiki"])
    return sorted(wikis)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("delivered", help="whether this month's run is already on the Hub")
    d.add_argument("--today", default="")
    d.add_argument("--dry-run", action="store_true")
    rd = sub.add_parser("record-delivery", help="record the draft pull request of this run")
    rd.add_argument("--today", default="")
    rd.add_argument("--version", required=True)
    rd.add_argument("--pr", type=int, required=True)
    w = sub.add_parser(
        "withdraw",
        help="take back a draft pull request that was closed without a merge",
        description="Take back the delivery of a monthly version whose draft pull request was "
        "closed without a merge, so that its month can run again. It sends no request, so it "
        "cannot see whether the pull request was merged: use it only when it was not. The "
        "version's files are moved into data/release/superseded/ (nothing is deleted), the "
        "month's steps are put back to do, and the record gets a line that says so. Closing the "
        "pull request is a separate step, on the dataset's page.",
    )
    w.add_argument("--version", required=True, help="the version the draft held, X.Y.Z")
    w.add_argument("--pr", type=int, required=True, help="the pull request's number")
    w.add_argument("--reason", required=True, help="why, in a few words; kept in the record")
    w.add_argument(
        "--from-step",
        default=REBUILD_FROM,
        metavar="NAME",
        help="the first step to do again (default: %(default)r, which builds everything again "
        "from what is stored, with no request; earlier steps can send requests)",
    )
    p = sub.add_parser("plan")
    p.add_argument("--index", required=True)
    p.add_argument("--today", default="")
    r = sub.add_parser("run")
    r.add_argument("--index", required=True)
    r.add_argument("--today", default="")
    r.add_argument("--version", required=True)
    r.add_argument("--since", required=True)
    r.add_argument("--doi", default="")
    r.add_argument("--dry-run", action="store_true")
    f = sub.add_parser("fetch-index", help="the dumps' index.json, through the project's client")
    f.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    exit_cleanly_on_term()
    if args.cmd == "fetch-index":
        return fetch_index(Path(args.out))
    if args.cmd == "withdraw":
        return withdraw(args.version, args.pr, args.reason, args.from_step)
    today = date.fromisoformat(args.today) if args.today else datetime.now(timezone.utc).date()
    if args.cmd == "delivered":
        e = delivered(run_of(today))
        if e is None:
            return 1
        how = e.get("state", "delivered")
        if e.get("pr"):
            how += f" #{e['pr']}"
        nothing = "nothing would run" if args.dry_run else "nothing to do"
        line = f"the run {run_of(today)} is already in {e.get('version')} ({how}): {nothing}"
        if e.get("state") == DRAFT and e.get(
            "pr"
        ):  # one line still: the job writes it to its log as it is
            command = withdraw_words(e.get("version"), e["pr"])
            line += f"; if #{e['pr']} was closed without a merge, take it back with {command}"
        print(line)
        return 0
    if args.cmd == "record-delivery":
        print(json.dumps(record_delivery(args.version, run_of(today), args.pr)))
        return 0
    index = json.loads(Path(args.index).read_text(encoding="utf-8"))
    rd = readiness(index, last_editions(), today)
    out = asdict(rd)
    out["not_done"] = {"count": len(rd.not_done), "first": rd.not_done[:10]}
    print(json.dumps({"readiness": out}, indent=1), flush=True)
    if args.cmd == "plan":
        return 0 if rd.ready else 1
    yesterday = (today - timedelta(days=1)).isoformat().replace("-", "")
    end = os.environ.get("CHATTAGCITE_VIEWS_END") or yesterday
    todo = steps(rd.run, args.index, args.since, args.version, end, args.doi, caps_from())
    state = load_state(rd.run)
    if args.dry_run:
        for st in todo:
            mark = "done" if st.name in state["done"] else "to do"
            env = " ".join(f"{k}={val}" for k, val in st.env)
            print(f"[{mark}] {st.name}: {env} {' '.join(st.argv[1:])}  (cap: {st.cap})")
        return 0
    if not rd.ready:
        return 1
    state.setdefault("starts", []).append(args.since)  # each night's caps count from its start
    save_state(state)
    code, stopped = run_steps(todo, state, log=sys.stdout)
    print(json.dumps({"run": rd.run, "done": state["done"], "stopped_at": stopped}), flush=True)
    if code == 0:
        usage = usage_against_caps(state["starts"], caps_from())
        out = Path("data/release") / f"{args.version}.usage.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(usage, indent=1) + "\n", encoding="utf-8")
        print(json.dumps({"caps": usage}), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
