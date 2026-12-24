"""A monthly version whose draft pull request was closed without a merge is taken back: every
refusal, the whole round on an invented month, and a stop after each part (no request; every
file is in a temporary folder)."""

from __future__ import annotations

import importlib.util
import json
from datetime import date, datetime, timezone
from pathlib import Path
from types import ModuleType

import pytest

from chattagcite import monthly, release

JAN, FEB = "20270101", "20270201"
FIRST = {"version": "0.1.0", "run": "20261201", "state": "published", "recorded": "2026-12-06"}
DRAFT = {
    "version": "0.1.1",
    "run": JAN,
    "state": "draft pull request",
    "pr": 7,
    "recorded": "2027-01-04T10:00:00Z",
}
LAST_FIVE = ["tables (final)", "validate", "numbers", "cover", "release"]


def helpers() -> ModuleType:
    """test_release.py's invented tables and facts."""
    path = Path(__file__).with_name("test_release.py")
    spec = importlib.util.spec_from_file_location("release_helpers", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def at(monkeypatch: pytest.MonkeyPatch, *when: int) -> None:
    monkeypatch.setattr(monthly, "_clock", lambda: datetime(*when, tzinfo=timezone.utc))


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty repository folder with the invented tables, as the job's working folder, on 5
    January 2027 at 16:00 UTC."""
    test_release = helpers()
    test_release.write_tables(tmp_path / "data/interim/tables")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("chattagcite.card.gather_facts", test_release.facts)
    monkeypatch.setattr(release, "hidden_names", lambda *a: test_release.NAMES)
    monkeypatch.setattr(monthly.subprocess, "Popen", lambda *a, **k: pytest.fail("a process"))
    at(monkeypatch, 2027, 1, 5, 16)
    return tmp_path


def record(*entries: dict) -> bytes:
    path = monthly.DELIVERIES
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in entries))
    return path.read_bytes()


def entries() -> list[dict]:
    return [json.loads(line) for line in monthly.DELIVERIES.read_text().splitlines()]


def files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def night(run: str, version: str = "0.1.1") -> tuple[int, str, list[str]]:
    """One night of the month's work: only the release step does something, as the job runs it."""
    ran: list[str] = []

    def runner(step: monthly.Step) -> int:
        ran.append(step.name)
        return release.main(list(step.argv[3:])) if step.name == "release" else 0

    todo = monthly.steps(run, "index.json", "S", version, "E")
    code, stopped = monthly.run_steps(todo, monthly.load_state(run), runner=runner)
    return code, stopped, ran


def delivered(day: str) -> int:
    return monthly.main(["delivered", "--today", day])


def withdraw(version: str = "0.1.1", pr: int = 7, *more: str, reason: str = "a wrong card") -> int:
    args = ["withdraw", "--version", version, "--pr", str(pr), "--reason", reason, *more]
    return monthly.main(args)


def january(run: str = JAN) -> Path:
    """January built and delivered as pull request #7, with everything it leaves beside it."""
    record(FIRST)
    assert night(run)[:2] == (0, "")
    pack = Path("data/release/0.1.1")
    Path("data/release/0.1.1.usage.json").write_text('{"nights": 1}\n')
    assert release.main(["kaggle", "--version", "0.1.1"]) == 0
    monthly.record_delivery("0.1.1", run, 7)
    return pack


# -- the refusals ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lines", "args", "words"),
    [
        ([FIRST], ("0.1.1", 7), "deliveries.jsonl has no delivery of 0.1.1."),
        ([], ("0.1.1", 7), "deliveries.jsonl has no delivery of 0.1.1."),
        ([FIRST], ("0.1.0", 7), "0.1.0 is recorded as 'published', not as a draft"),
        ([FIRST, DRAFT], ("0.1.1", 8), "the last delivery of 0.1.1 is pull request #7, not #8."),
        (
            [FIRST, DRAFT, {**DRAFT, "state": "withdrawn"}],
            ("0.1.1", 7),
            "0.1.1 (pull request #7) is withdrawn already (2027-01-04T10:00:00Z).",
        ),
        (  # withdrawn and delivered again as #9: #7 is the old one
            [FIRST, DRAFT, {**DRAFT, "state": "withdrawn"}, {**DRAFT, "pr": 9}],
            ("0.1.1", 7),
            "the last delivery of 0.1.1 is pull request #9, not #7.",
        ),
        (  # 0.1.10 was built on a main that held 0.1.9: 0.1.9 was merged
            [FIRST, {**DRAFT, "version": "0.1.9"}, {**DRAFT, "version": "0.1.10", "run": FEB}],
            ("0.1.9", 7),
            "the record holds a later version, 0.1.10: the dataset has moved past 0.1.9",
        ),
        (
            [FIRST, DRAFT],
            ("0.1.1", 7, "--from-step", "tables"),
            "'tables' is not a step of the month. The steps: snapshot plan, snapshot, ",
        ),
    ],
    ids=["no-entry", "empty", "published", "number", "withdrawn", "old-number", "later", "step"],
)
def test_a_refusal_writes_nothing(root: Path, capsys, lines, args, words) -> None:
    before = record(*lines)
    pack = Path("data/release") / args[0]
    pack.mkdir()
    (pack / "manifest.json").write_text("{}")
    monthly.save_state({"run": JAN, "done": monthly.step_names()})
    everything = files(root)
    assert withdraw(*args) == 2
    said = capsys.readouterr().out
    assert said.startswith("refused: ") and said.endswith(" Nothing was written.\n")
    assert words in said and said.count("\n") == 1
    assert monthly.DELIVERIES.read_bytes() == before and files(root) == everything


def test_a_withdrawal_needs_a_reason(root: Path, capsys) -> None:
    before = record(FIRST, DRAFT)
    assert withdraw(reason="  ") == 2
    assert "refused: a withdrawal needs a reason." in capsys.readouterr().out
    assert monthly.DELIVERIES.read_bytes() == before
    with pytest.raises(SystemExit):  # and the option itself
        monthly.main(["withdraw", "--version", "0.1.1", "--pr", "7"])


def test_an_unknown_step_is_refused_with_every_name(root: Path, capsys) -> None:
    record(FIRST, DRAFT)
    assert withdraw("0.1.1", 7, "--from-step", "nothing") == 2
    said = capsys.readouterr().out
    assert all(name in said for name in monthly.step_names()) and "'nothing'" in said


# -- the whole round ---------------------------------------------------------------------------


def test_a_withdrawal_from_start_to_end(root: Path, monkeypatch, capsys) -> None:
    pack = january()
    old = files(pack)
    old_facts = release.facts_path(pack).read_bytes()
    first_lines = monthly.DELIVERIES.read_bytes()
    capsys.readouterr()
    assert delivered("2027-01-05") == 0  # the guard: the draft holds the month
    assert capsys.readouterr().out == (
        f"the run {JAN} is already in 0.1.1 (draft pull request #7): nothing to do; if #7 was "
        "closed without a merge, take it back with python -m chattagcite.monthly withdraw "
        "--version 0.1.1 --pr 7 --reason TEXT\n"
    )

    assert withdraw() == 0
    said = capsys.readouterr().out
    # 1. moved, none deleted: the pack, its facts, its usage file and its Kaggle folder
    assert not [p for p in Path("data/release").iterdir() if p.name.startswith("0.1.1")]
    aside = {p.name for p in Path("data/release/superseded").iterdir()}
    name = "0.1.1-withdrawn-20270105T160000Z"
    assert aside == {name, f"{name}.facts.json", f"{name}.usage.json", f"{name}-kaggle"}
    kept = Path("data/release/superseded") / name
    assert files(kept) == old and release.facts_path(kept).read_bytes() == old_facts
    assert all(f"data/release/superseded/{n}" in said for n in aside)
    # 2. the steps from the last tables on are to do again, the others stay done
    done = monthly.load_state(JAN)["done"]
    assert done == [n for n in monthly.step_names() if n not in LAST_FIVE]
    assert f"to do again for the run {JAN}: {', '.join(LAST_FIVE)}" in said
    # 3. one more line, the earlier ones as they were
    assert monthly.DELIVERIES.read_bytes().startswith(first_lines)
    assert len(entries()) == 3 and entries()[-1] == {
        "version": "0.1.1", "run": JAN, "pr": 7, "state": "withdrawn", "reason": "a wrong card",
        "recorded": "2027-01-05T16:00:00Z",
    }  # fmt: skip
    assert "next: the next start (days 4 to 12) goes on at 'tables (final)'" in said

    # the guard lets the month run again, and says nothing
    assert delivered("2027-01-05") == 1 and capsys.readouterr().out == ""
    code, stopped, ran = night(JAN)
    assert (code, stopped, ran) == (0, "", LAST_FIVE)
    assert "is built already" not in capsys.readouterr().out  # a new pack, not the old one
    assert pack.exists() and release.facts_path(pack).exists() and files(kept) == old

    # a second delivery counts again
    argv = ["record-delivery", "--today", "2027-01-06", "--version", "0.1.1", "--pr", "8"]
    assert monthly.main(argv) == 0
    capsys.readouterr()
    assert delivered("2027-01-07") == 0
    assert f"the run {JAN} is already in 0.1.1 (draft pull request #8)" in capsys.readouterr().out
    # and can be taken back in its turn
    at(monkeypatch, 2027, 1, 7, 16)
    assert withdraw("0.1.1", 7) == 2 and withdraw("0.1.1", 8) == 0
    assert delivered("2027-01-07") == 1


def test_from_step_puts_back_every_later_step(root: Path, capsys) -> None:
    january()
    assert withdraw("0.1.1", 7, "--from-step", "history") == 0
    names = monthly.step_names()
    assert monthly.load_state(JAN)["done"] == names[: names.index("history")]
    assert "goes on at 'history'" in capsys.readouterr().out


def test_a_version_with_no_pack_and_no_state_is_withdrawn_too(root: Path, capsys) -> None:
    record(FIRST, DRAFT)
    assert withdraw() == 0
    said = capsys.readouterr().out
    assert "moved: nothing (data/release holds no file of 0.1.1)" in said
    assert not monthly.state_path(JAN).exists()  # no state is made up
    assert entries()[-1]["state"] == "withdrawn"


def test_what_comes_next_depends_on_the_day() -> None:
    def says(day: date) -> str:
        return monthly.after_withdrawal("0.1.1", JAN, 7, "tables (final)", day)

    early = says(date(2027, 1, 6))
    assert "goes on at 'tables (final)', builds 0.1.1 again" in early
    assert "While #7 is still open, it stops at 'open pull request' instead." in early
    assert says(date(2027, 1, 11)) == early
    late = says(date(2027, 1, 12))
    assert "after it, the next month's run builds 0.1.1 and carries this month too" in late
    assert says(date(2027, 2, 3)).startswith(f"the month of {JAN} is over; the next monthly run")


def test_the_guards_line_for_a_published_version_names_no_command(root: Path, capsys) -> None:
    record(FIRST)
    assert delivered("2026-12-12") == 0
    line = "the run 20261201 is already in 0.1.0 (published): nothing to do\n"
    assert capsys.readouterr().out == line


# -- a stop in the middle ----------------------------------------------------------------------


def stop(*a, **k):
    raise KeyboardInterrupt


@pytest.mark.parametrize("part", ["during the moves", "after 1", "after 2"])
def test_a_withdrawal_that_stopped_can_be_run_again(root: Path, monkeypatch, capsys, part) -> None:
    pack = january()
    old, before = files(pack), monthly.DELIVERIES.read_bytes()
    with monkeypatch.context() as m:
        if part == "during the moves":
            real, seen = Path.rename, []

            def some(self: Path, target: Path) -> Path:
                seen.append(self.name)
                return stop() if len(seen) == 3 else real(self, target)

            m.setattr(Path, "rename", some)
        else:
            m.setattr(monthly, "reopen_steps" if part == "after 1" else "record_withdrawal", stop)
        with pytest.raises(KeyboardInterrupt):
            withdraw()
    # until the last part is done the month stays held, so no night works on half of it
    assert monthly.DELIVERIES.read_bytes() == before and delivered("2027-01-05") == 0
    if part == "during the moves":
        assert pack.exists() and seen[-1] == "0.1.1.facts.json"  # the pack goes last
    assert withdraw() == 0
    aside = Path("data/release/superseded")
    assert not [p for p in Path("data/release").iterdir() if p.name.startswith("0.1.1")]
    assert len(list(aside.iterdir())) == 4  # nothing was lost on the way
    assert old in [files(p) for p in aside.iterdir() if p.is_dir()]
    assert monthly.load_state(JAN)["done"] == monthly.step_names()[:-5]
    assert [e["state"] for e in entries()] == ["published", "draft pull request", "withdrawn"]
    assert delivered("2027-01-05") == 1


def test_after_the_last_part_a_second_run_is_refused(root: Path, capsys) -> None:
    january()
    assert withdraw() == 0
    everything = files(root)
    assert withdraw() == 2 and "is withdrawn already" in capsys.readouterr().out
    assert files(root) == everything


def test_nothing_is_written_over(root: Path) -> None:
    january()
    there = Path("data/release/superseded/0.1.1-withdrawn-X.facts.json")
    there.parent.mkdir()
    there.write_text("older")
    with pytest.raises(FileExistsError):
        monthly.move_aside("0.1.1", "X")
    assert there.read_text() == "older"


# -- a pack is never another month's -----------------------------------------------------------


def february(monkeypatch: pytest.MonkeyPatch) -> tuple[int, str, list[str]]:
    at(monkeypatch, 2027, 2, 4, 9)
    return night(FEB)


def test_the_release_step_names_the_run_and_the_facts_keep_it(root: Path) -> None:
    argv = monthly.steps(JAN, "i.json", "S", "0.1.1", "E")[-1].argv
    assert argv[argv.index("--run") + 1] == JAN
    pack = january()
    facts = json.loads(release.facts_path(pack).read_text())
    assert facts["run"] == JAN
    # beside the pack only: what is published does not change
    assert "run" not in json.loads((pack / "manifest.json").read_text())
    assert not [name for name, data in files(pack).items() if JAN.encode() in data]


def test_januarys_pack_met_by_february_is_refused_with_the_command(
    root: Path, monkeypatch, capsys
) -> None:
    pack = january()
    old = files(root / "data/release")
    capsys.readouterr()
    assert delivered("2027-02-04") == 1  # February is not held
    code, stopped, ran = february(monkeypatch)
    assert (code, stopped) == (2, "release") and ran == monthly.step_names()
    said = capsys.readouterr().out
    assert (
        f"PROBLEM the pack of 0.1.1 was built for the run {JAN}, not for {FEB}. Its pull request "
        "#7 was not merged: take it back with python -m chattagcite.monthly withdraw "
        "--version 0.1.1 --pr 7 --reason TEXT\n"
    ) in said
    assert "checking it" not in said and "checks: all passed" not in said
    assert files(root / "data/release") == old  # nothing was built, moved or changed
    # the command as the message gives it, then the next night builds February's own pack
    assert monthly.main(["withdraw", *said.split("monthly withdraw ")[1].split()]) == 0
    assert f"next: the month of {JAN} is over" in capsys.readouterr().out
    assert night(FEB) == (0, "", ["release"])
    assert json.loads(release.facts_path(pack).read_text())["run"] == FEB
    assert delivered("2027-02-05") == 1
    monthly.record_delivery("0.1.1", FEB, 8)
    assert delivered("2027-02-05") == 0
    assert "0.1.1 (draft pull request #8)" in capsys.readouterr().out


def test_a_pack_that_was_never_delivered_is_refused_with_its_files(
    root: Path, monkeypatch, capsys
) -> None:
    record(FIRST)
    assert night(JAN)[0] == 0  # built, but its delivery failed every night: no line for it
    capsys.readouterr()
    assert february(monkeypatch)[:2] == (2, "release")
    said = capsys.readouterr().out
    assert f"was built for the run {JAN}, not for {FEB}. The record holds no draft of it" in said
    assert "move 0.1.1, 0.1.1.facts.json and, if they are there, 0.1.1.usage.json" in said
    assert "monthly withdraw" not in said  # which would refuse it
    assert withdraw() == 2


def test_the_same_months_pack_is_checked_and_not_built_again(root: Path, capsys) -> None:
    pack = january()
    old = files(pack)
    capsys.readouterr()
    args = ["build", "--version", "0.1.1", "--final", "--repo-public"]
    assert release.main([*args, "--run", JAN]) == 0
    said = capsys.readouterr().out
    assert "0.1.1 is built already: checking it" in said and "checks: all passed" in said
    assert release.main(args) == 0  # by hand, no run named: checked, as before
    assert files(pack) == old


def test_a_pack_whose_facts_name_no_run_is_only_checked(root: Path, capsys) -> None:
    record(FIRST)
    args = ["build", "--version", "0.1.0", "--final", "--repo-public"]
    assert release.main(args) == 0  # built by hand, as 0.1.0 was
    assert "run" not in json.loads(Path("data/release/0.1.0.facts.json").read_text())
    capsys.readouterr()
    assert release.main([*args, "--run", JAN]) == 0
    assert "0.1.0 is built already: checking it" in capsys.readouterr().out


def test_the_kaggle_folder_is_built_through_links(root: Path, tmp_path: Path, capsys) -> None:
    """Another folder can link to a pack and to its facts, and have the Kaggle folder built
    there: it needs no run, and nothing is written beside the pack."""
    pack = january().resolve()
    before = files(root / "data/release")
    place = tmp_path / "elsewhere"
    place.mkdir()
    (place / "0.1.1").symlink_to(pack)
    (place / "0.1.1.facts.json").symlink_to(release.facts_path(pack))
    assert release.main(["kaggle", "--version", "0.1.1", "--out", str(place)]) == 0
    folder = place / "0.1.1-kaggle"
    assert release.kaggle_check(folder) == []
    assert files(folder) == files(pack.parent / "0.1.1-kaggle")
    assert files(root / "data/release") == before
