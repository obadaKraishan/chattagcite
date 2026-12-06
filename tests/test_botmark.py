"""The bot mark of removing edits on an invented wiki: what is asked (revision ids only), what is
kept (yes, no or unknown; bot names only as counts) and the shares. No real account."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from chattagcite import botmark, models, monthly, tables
from chattagcite.http import BudgetExceeded

HUMAN = "Zz Person"  # an invented account; it must not reach any file
IP = "192.0.2.7"  # a documentation address
BOT = "ZzStripBot"
GLOBAL_BOT = "ZzGlobalBot"


class FakeWiki:
    """Answers the three requests the bot mark makes; fails on anything that names a user."""

    def __init__(self, over_after: int | None = None) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.over_after = over_after
        self.revs = {
            101: {"user": BOT},
            102: {"user": HUMAN},
            103: {"user": IP, "anon": True},
            104: {"user": "~2026-12345-6", "temp": True},
            105: {"userhidden": True},
            106: {"user": GLOBAL_BOT},
        }

    def action(self, host: str, params: dict) -> dict:
        if self.over_after is not None and len(self.calls) >= self.over_after:
            raise BudgetExceeded("over")
        self.calls.append((host, dict(params)))
        text = json.dumps(params)
        assert HUMAN not in text and IP not in text and "userid" not in text
        if params.get("list") == "allusers":
            assert params["augroup"] == "bot"
            if "aucontinue" not in params:
                return {"query": {"allusers": [{"userid": 1, "name": "AaBot"}]},
                        "continue": {"aucontinue": "B"}}  # fmt: skip
            return {"query": {"allusers": [{"userid": 2, "name": BOT}]}}
        if params.get("list") == "globalallusers":
            assert host == botmark.META and params["agugroup"] == "global-bot"
            return {"query": {"globalallusers": [{"id": 9, "name": GLOBAL_BOT}]}}
        assert params["prop"] == "revisions" and params["rvprop"] == "ids|user"
        ids = [int(x) for x in params["revids"].split("|")]
        assert len(ids) <= botmark.BATCH
        revs = [{"revid": i, **self.revs[i]} for i in ids if i in self.revs]
        out: dict = {"query": {"pages": [{"pageid": 1, "revisions": revs}]}}
        missing = [i for i in ids if i not in self.revs]
        if missing:
            out["query"]["badrevids"] = {str(i): {"revid": i} for i in missing}
        return out


def res(key: str, rev: int | None, kind: str) -> dict:
    status = "found" if rev else ""
    return {"key": key, "remove_status": status, "removed_rev": rev, "removal_type": kind}


def history(path: Path) -> Path:
    lines = [
        {"wiki": "zzwiki", "page_id": 1, "results": [
            res("a", 101, "tag_stripped"), res("b", 101, "tag_stripped"),
            res("c", 102, "revert"), res("d", None, ""),
        ]},
        {"wiki": "zzwiki", "page_id": 2, "results": [res("e", 999, "revert")]},
        # page 2 read again: its latest line replaces the one above
        {"wiki": "zzwiki", "page_id": 2, "results": [
            res("e", 103, "revert"), res("f", 104, "tag_stripped"),
            res("g", 105, "citation_removed"), res("h", 106, "tag_stripped"),
            res("i", 107, "section_removed"),
        ]},
    ]  # fmt: skip
    path.write_text("".join(json.dumps(x) + "\n" for x in lines))
    return path


def test_marks_keep_yes_no_unknown_and_no_person(tmp_path: Path) -> None:
    revs = botmark.removals(history(tmp_path / "results.jsonl"))
    assert {(r.rev, r.removal_type) for r in revs} >= {
        (101, "tag_stripped"),
        (107, "section_removed"),
    }
    assert 999 not in {r.rev for r in revs}  # replaced by the page's later line
    wiki = FakeWiki()
    lists = botmark.BotLists(tmp_path / "bots", day="2026-12-06")
    marks, accounts = tmp_path / "marks.jsonl", tmp_path / "accounts.json"
    out = botmark.run(wiki, revs, {"zzwiki": "zz.wikipedia.org"}, lists, marks, accounts)
    got = botmark.read_marks(marks)
    assert got == {
        ("zzwiki", 101): "yes", ("zzwiki", 102): "no", ("zzwiki", 103): "no",
        ("zzwiki", 104): "no", ("zzwiki", 105): "unknown", ("zzwiki", 106): "yes",
        ("zzwiki", 107): "unknown",
    }  # fmt: skip
    assert out["marked"] == {"yes": 2, "no": 3, "unknown": 2} and out["stopped"] == ""
    # one global list, two pages of the edition's list, one revision batch
    assert len(wiki.calls) == 4
    written = marks.read_text() + accounts.read_text() + lists.path.read_text()
    assert HUMAN not in written and IP not in written and "~2026" not in written
    assert json.loads(accounts.read_text()) == {
        "zzwiki": {BOT: {"tag_stripped": 2}, GLOBAL_BOT: {"tag_stripped": 1}}
    }
    lines = [json.loads(x) for x in marks.read_text().splitlines()]
    assert {x.get("why") for x in lines} == {
        None,
        "the user is hidden",
        "the revision cannot be read",
    }
    assert all(x["lists_read"] == "2026-12-06" for x in lines)
    # a second run asks nothing: every revision is marked, and the lists of the day are kept
    wiki2 = FakeWiki()
    botmark.run(wiki2, revs, {"zzwiki": "zz.wikipedia.org"}, botmark.BotLists(tmp_path / "bots",
                day="2026-12-06"), marks, accounts)  # fmt: skip
    assert wiki2.calls == []
    assert botmark.top_bots(json.loads(accounts.read_text()), "tag_stripped") == [
        {"wiki": "zzwiki", "bot": BOT, "removals": 2},
        {"wiki": "zzwiki", "bot": GLOBAL_BOT, "removals": 1},
    ]


def test_a_budget_stop_keeps_what_was_marked(tmp_path: Path) -> None:
    revs = botmark.removals(history(tmp_path / "results.jsonl"))
    lists = botmark.BotLists(tmp_path / "bots", day="2026-12-06")
    out = botmark.run(FakeWiki(over_after=1), revs, {"zzwiki": "zz.wikipedia.org"}, lists,
                      tmp_path / "marks.jsonl", tmp_path / "accounts.json")  # fmt: skip
    assert out["stopped"] == "cap" and botmark.read_marks(tmp_path / "marks.jsonl") == {}
    todo = botmark.to_mark(revs, {})
    assert todo == {"zzwiki": [101, 102, 103, 104, 105, 106, 107]}
    assert botmark.calls_needed(todo, {"global"}) == 2 and botmark.calls_needed({}, set()) == 0


def test_tables_carry_the_mark_beside_the_removal(tmp_path: Path) -> None:
    t = datetime(2026, 6, 3, tzinfo=timezone.utc)
    link = {"link_id": "x", "wiki": "zzwiki", "page_id": 1, "namespace": 0, "status": "gone",
            "tag": "chatgpt"}  # fmt: skip
    h = {"add_status": "found", "added_rev": 1, "added_at": "2026-05-01T00:00:00Z",
         "remove_status": "found", "removed_rev": 101, "removed_at": "2026-06-03T00:00:00Z",
         "removal_type": "tag_stripped"}  # fmt: skip
    hist = {"x": h}
    out = tables.add_history([dict(link)], hist, marks={("zzwiki", 101): "yes"})
    assert out[0]["removed_by_bot"] == "yes"
    out = tables.add_history([dict(link)], hist, marks={})
    assert out[0].get("removed_by_bot") is None  # not marked yet
    with pytest.raises(ValueError, match="needs a removing revision"):
        models.EnwikiFilterAddition(
            rev_id=1, timestamp=t, page_id=1, namespace=0, title="Zz", created_page=False,
            url="https://a.example/?utm_source=chatgpt.com", host="a.example", tag="chatgpt",
            placement="first_param", wrapper="none", filter_action="tag", in_change_tag=True,
            removed_by_bot="no",
        )  # fmt: skip
    marks = tmp_path / "m.jsonl"
    marks.write_text('{"wiki": "zzwiki", "rev": 5, "removed_by_bot": "no"}\n'
                     '{"wiki": "zzwiki", "rev": 5, "removed_by_bot": "yes"}\n')  # fmt: skip
    assert tables.read_bot_marks(marks) == {("zzwiki", 5): "yes"}


def test_shares_by_pool_and_type() -> None:
    def row(wiki: str, rev: int | None, kind: str | None, mark: str | None) -> dict:
        return {"wiki": wiki, "removed_rev_id": rev, "removal_type": kind, "removed_by_bot": mark}

    links = [
        row("hewiki", 1, "tag_stripped", "yes"),
        row("hewiki", 2, "tag_stripped", "no"),
        row("zzwiki", 3, "revert", "unknown"),
        row("zzwiki", None, None, None),
    ]
    filt = [{"removed_rev_id": 4, "reached_snapshot": False, "removal_type": "tag_stripped",
             "removed_by_bot": "yes"},
            {"removed_rev_id": 5, "reached_snapshot": True, "removal_type": "revert",
             "removed_by_bot": "no"}]  # fmt: skip
    s = botmark.shares(links, filt)
    assert s["hewiki"]["tag_stripped"] == {
        "removals": 2,
        "yes": 1,
        "no": 1,
        "bot_share_of_known": 0.5,
    }
    assert s["enwiki filter route"]["all types"]["removals"] == 1  # the snapshot's row is in links
    assert s["all"]["all types"]["removals"] == 4 and s["all"]["all types"]["unknown"] == 1


def test_the_monthly_job_marks_after_the_history() -> None:
    names = [s.name for s in monthly.steps("20270101", "i.json", "S", "0.1.2", "E")]
    assert names.index("bot marks") == names.index("history") + 1
    assert names.index("bot marks") < names.index("tables (history)")


def test_the_card_gives_the_shares_and_says_what_is_read() -> None:
    from chattagcite import card

    marks = {
        "stripped": {"yes": 9, "no": 1, "known": 10},
        "other": {"yes": 1, "no": 19, "known": 20},
        "own_stripped": {
            "hewiki": {"yes": 4, "no": 0, "known": 4},
            "idwiki": {"yes": 0, "no": 3, "known": 3},
        },
        "unknown": 0,
        "not_marked": 0,
        "lists_read": "2026-12-06",
    }
    text = card.bot_mark_text({"bot_marks": marks})
    assert text.startswith("Accounts in a bot group made 90% of the dated stripped-tag removals")
    assert "100% in Hebrew (4 of 4) and 0% in Indonesian (0 of 3)" in text
    assert "not at the time of the edit; every removing edit's account could be read." in text
    assert card.bot_mark_text({"bot_marks": None}) == ""
    w = {"cells": {"a": {"population": 49, "labelled": 1}, "b": {"population": 51, "labelled": 9}}}
    assert card.single_row_weight(w) == "about half of that weight rests on three labelled rows"


def test_each_caps_use_for_the_pull_request(tmp_path: Path) -> None:
    log = tmp_path / "usage_log.csv"
    d, en, an = "dumps.wikimedia.org", "en.wikipedia.org", "wikimedia.org"
    el = "/enwiki/20270101/enwiki-20270101-externallinks.sql.gz"
    ct = "/enwiki/20270101/enwiki-20270101-change_tag.sql.gz"
    pv = "/api/rest_v1/metrics/pageviews/x"
    rows = [
        ("2027-01-04T08:50:00Z", d, el, 5_000_000_000, "dumps"),
        ("2027-01-04T09:30:00Z", d, ct, 6_700_000_000, "dumps"),
        ("2027-01-04T10:00:00Z", en, "/w/api.php?action=query", 300, "action"),
        ("2027-01-05T09:00:00Z", an, pv, 900, "analytics"),
        ("2027-01-05T09:00:01Z", an, pv, 900, "analytics"),
        ("2027-01-03T09:00:00Z", en, "/w/api.php?action=query", 300, "action"),
    ]
    log.write_text("time,method,host,path,status,bytes,kind\n" + "".join(
        f"{t},GET,{h},{p},200,{b},{k}\n" for t, h, p, b, k in rows))  # fmt: skip
    u = monthly.usage_against_caps(["2027-01-04T08:47:00Z", "2027-01-05T08:47:00Z"],
                                   monthly.Caps(), log)  # fmt: skip
    assert u["nights"] == 2
    assert u["externallinks_gb"] == {"used": 5.0, "busiest_night": 5.0, "cap": 25.0,
                                     "busiest_night_share": 0.2}  # fmt: skip
    assert u["change_tag_gb"]["used"] == 6.7 and u["action_calls"]["used"] == 1
    assert u["analytics_calls"] == {"used": 2, "busiest_night": 2, "cap": 24_000,
                                    "busiest_night_share": 0.0}  # fmt: skip


def test_the_bot_page_sentence_points_to_the_count_when_there_are_marks() -> None:
    from chattagcite import card

    approval = {"bot": "ZzBot", "task": "1", "wiki": "enwiki", "title": "Zz", "does": "strips"}
    pages = {"editions": 20, "approvals_naming_a_bot": [approval]}
    old = card.bot_text({"bot_pages": pages})
    assert old.endswith("a stripped tag may come from an editor, a tool or a bot.")
    new = card.bot_text({"bot_pages": pages, "bot_marks": {"stripped": {"known": 1}}})
    assert new.endswith(
        "How many removals bot accounts made is counted next; the others came from editors, "
        "some using tools."
    )
    assert "cannot tell" not in new
