"""The blind hand-check workbook, its key and the scoring (invented removals only)."""

import csv
from pathlib import Path

from openpyxl import load_workbook

from chattagcite import handcheck
from chattagcite.handcheck import Removal

URL = "https://news.example.org/a/1?utm_source=chatgpt.com"


def removals() -> list[Removal]:
    out = []
    for i, t in enumerate(handcheck.RULE_TYPES * 6):
        deleted = t == "article_deleted"
        out.append(
            Removal(
                wiki="xxwiki",
                host="xx.wikipedia.org",
                page_id=100 + i,
                url=URL.replace("/1?", f"/{i}?"),
                tag="chatgpt",
                rule_type=t,
                rev_id=None if deleted else 5000 + i,
                title=f"Article {i}" if deleted else "",
            )
        )
    return out


def test_draw_is_stratified_and_shuffled() -> None:
    chosen, take = handcheck.draw(removals(), 21, seed=7)
    assert len(chosen) == 21 and set(take.values()) == {3}
    again, _ = handcheck.draw(removals(), 21, seed=7)
    assert chosen == again  # a fixed seed
    types = [r.rule_type for r in chosen]
    assert types != sorted(types, key=handcheck.RULE_TYPES.index)  # the order shows no type
    assert handcheck.allocate({"a": 50, "b": 3, "c": 50}, 20) == {"a": 9, "b": 3, "c": 8}


def test_workbook_is_blind_with_dropdowns_and_a_separate_key(tmp_path: Path) -> None:
    chosen, _ = handcheck.draw(removals(), 14, seed=1)
    book = tmp_path / "removal_handcheck.xlsx"
    key = tmp_path / "key.csv"
    handcheck.write_workbook(chosen, book, ["Hand check of removals"])
    handcheck.write_key(chosen, key)
    wb = load_workbook(book)
    assert wb.sheetnames == ["Guide", "Check"]
    guide = [c.value for c in wb["Guide"]["A"] if c.value]
    assert [g for g in guide if g in handcheck.TYPES] == list(handcheck.TYPES)  # in order
    check = wb["Check"]
    head = [c.value for c in check[1]]
    assert head == list(handcheck.CHECK_COLUMNS)
    cells = {str(c.value) for row in check.iter_rows(min_row=2) for c in row if c.value}
    assert not cells & set(handcheck.TYPES)  # no rule type on the sheet
    links = [check.cell(row=i, column=3).value for i in range(2, 16)]
    assert all(x.startswith("https://xx.wikipedia.org/w/index.php?") for x in links)
    assert any("Special:Log&type=delete&page=Article_" in x for x in links)
    assert check.cell(row=2, column=4).value == "utm_source=chatgpt.com"
    assert check.cell(row=2, column=5).value == "news.example.org"
    formulas = [dv.formula1 for dv in check.data_validations.dataValidation]
    assert any("not_removed" in f for f in formulas) and '"yes,no"' in formulas
    rows = list(csv.DictReader(key.open()))
    assert [r["rule_type"] for r in rows] == [r.rule_type for r in chosen]


def test_labels_are_read_back_and_scored(tmp_path: Path) -> None:
    chosen, _ = handcheck.draw(removals(), 7, seed=3)
    book = tmp_path / "b.xlsx"
    key = tmp_path / "k.csv"
    handcheck.write_workbook(chosen, book, ["Guide"])
    handcheck.write_key(chosen, key)
    wb = load_workbook(book)
    ws = wb["Check"]
    for i, r in enumerate(chosen, 2):
        mine = r.rule_type if i % 2 == 0 else "not_removed"
        ws.cell(row=i, column=6, value=mine)
        ws.cell(row=i, column=7, value="yes" if i < 5 else "no")
    wb.save(book)
    labels = handcheck.read_labels(book)
    res = handcheck.score(labels, list(csv.DictReader(key.open())))
    assert res["all"]["labelled"] == 7 and res["all"]["agree"] == 4
    assert res["person_not_removed"] == 3 and res["labels_outside_the_choices"] == []
    assert res["sure"]["labelled"] == 3
    assert sum(v["agree"] for v in res["all"]["by_rule_type"].values()) == 4
    assert res["all"]["by_person_type"]["not_removed"] == {"labelled": 3, "agree": 0}
    left = handcheck.score(labels, list(csv.DictReader(key.open())), exclude={1, 2})
    assert left["all"]["labelled"] == 5 and left["rows_left_out"] == [1, 2]
    assert handcheck.kappa([("a", "a"), ("a", "b"), ("b", "b"), ("b", "b")]) == 0.5
    assert handcheck.kappa([]) is None
    assert handcheck.tag_text("chatgpt|copilot") == "utm_source=chatgpt.com; utm_source=copilot.com"


def test_only_removals_that_can_be_opened_are_drawn() -> None:
    base = {"wiki": "xxwiki", "host": "xx.wikipedia.org", "url": URL, "tag": "chatgpt"}
    no_rev = Removal(page_id=1, rule_type="unknown", rev_id=None, title="T", **base)
    deleted_no_title = Removal(page_id=2, rule_type="article_deleted", rev_id=None, **base)
    ok = Removal(page_id=3, rule_type="unknown", rev_id=9, **base)
    assert not handcheck.openable(no_rev) and not handcheck.openable(deleted_no_title)
    chosen, _ = handcheck.draw([no_rev, deleted_no_title, ok], 5, seed=1)
    assert chosen == [ok]
