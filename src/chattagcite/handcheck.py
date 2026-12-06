"""A blind hand check of the removal types: a workbook for a person to label, a separate key
with the rules' types, and the agreement between the two.

The workbook has a "Guide" sheet (the eight choices, in the order they are checked) and a
"Check" sheet: one row per removal, in shuffled order, with the edition, the link to open (the
removing edit's diff, or for a deleted article its deletion log entry), the tag and the site the
tagged link pointed to, and three columns for the person: a type from a dropdown, whether they
are sure, and a note. The rules' types are not in the workbook; they are in the key, kept
apart. No page text and no account name is written: the person opens each link in a browser.
"""

from __future__ import annotations

import csv
import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from chattagcite import patterns

#: The eight choices, in the order they are checked (the first that fits), with their meaning.
CHOICES: tuple[tuple[str, str], ...] = (
    ("article_deleted", "the article itself was deleted."),
    ("article_redirected", "the article was turned into a redirect to another page."),
    (
        "revert",
        "the edit undid earlier edits (its summary says undid, reverted, rv, restored or "
        "rollback, or the page went back to an older version).",
    ),
    (
        "tag_stripped",
        "the same address stays, but without the tag (for example ?utm_source=chatgpt.com is "
        "gone).",
    ),
    ("section_removed", "a whole paragraph, list or section was removed, with the citation in it."),
    (
        "citation_removed",
        "the citation with the link was removed, or replaced by another source, while the text "
        "around it stays.",
    ),
    (
        "not_removed",
        "the tagged link is still there after this edit, so the wrong edit was picked.",
    ),
    ("unknown", "I can't tell."),
)
TYPES = tuple(c for c, _ in CHOICES)
#: The rules' types that a person can check (the rules never answer ``not_removed``).
RULE_TYPES = tuple(t for t in TYPES if t != "not_removed")
CHECK_COLUMNS = ("row", "edition", "open", "tag", "site", "your_type", "sure", "note")
KEY_COLUMNS = ("row", "wiki", "page_id", "rev_id", "url", "source", "rule_type")


@dataclass(frozen=True)
class Removal:
    """One removal the rules typed: where it is and how to open it."""

    wiki: str
    host: str
    page_id: int
    url: str
    tag: str
    rule_type: str
    rev_id: int | None  # the removing revision; None for a deleted article
    title: str = ""  # the article's title, for a deleted article's log entry
    source: str = "snapshot"  # snapshot | filter_route

    def link(self) -> str:
        if self.rev_id is not None:
            return f"https://{self.host}/w/index.php?diff={self.rev_id}"
        page = quote(self.title.replace(" ", "_"), safe="")
        return f"https://{self.host}/w/index.php?title=Special:Log&type=delete&page={page}"


def tag_text(tag: str) -> str:
    """The tag as it is written in a URL (``utm_source=chatgpt.com``), several joined by "; "."""
    return "; ".join(patterns.BY_KEY[t].text if t in patterns.BY_KEY else t for t in tag.split("|"))


def site(url: str) -> str:
    rest = url.split("//", 1)[1] if "//" in url else url
    return rest.split("/", 1)[0].split("?", 1)[0].lower()


def allocate(sizes: dict[str, int], n: int) -> dict[str, int]:
    """About n/len(sizes) from each type; a type with fewer gives the rest to the others."""
    take = dict.fromkeys(sizes, 0)
    left = n
    open_types = [t for t in sizes if sizes[t] > 0]
    while left > 0 and open_types:
        share = max(1, left // len(open_types))
        for t in list(open_types):
            add = min(share, sizes[t] - take[t], left)
            take[t] += add
            left -= add
            if take[t] >= sizes[t]:
                open_types.remove(t)
            if left == 0:
                break
    return take


def openable(r: Removal) -> bool:
    """A deleted article opens on its deletion log entry (it needs a title); any other removal
    opens on its removing edit's diff (it needs the revision)."""
    if r.rule_type == "article_deleted":
        return bool(r.title)
    return r.rev_id is not None


def draw(removals: Iterable[Removal], n: int, seed: int) -> tuple[list[Removal], dict[str, int]]:
    """A sample stratified by the rules' type, in shuffled order (the order shows no type)."""
    by_type: dict[str, list[Removal]] = {t: [] for t in RULE_TYPES}
    for r in sorted(removals, key=lambda r: (r.wiki, r.page_id, r.rev_id or 0, r.url)):
        if r.rule_type in by_type and openable(r):
            by_type[r.rule_type].append(r)
    take = allocate({t: len(v) for t, v in by_type.items()}, n)
    rng = random.Random(seed)
    chosen = [r for t in RULE_TYPES for r in rng.sample(by_type[t], take[t])]
    rng.shuffle(chosen)
    return chosen, take


def write_workbook(chosen: list[Removal], path: Path, guide: list[str]) -> None:
    """The "Guide" and "Check" sheets, with dropdowns for the person's columns."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    g = wb.active
    g.title = "Guide"
    g.column_dimensions["A"].width = 24
    g.column_dimensions["B"].width = 100
    r = 1
    for line in guide:
        g.cell(row=r, column=1, value=line).alignment = Alignment(wrap_text=False)
        r += 1
    r += 1
    g.cell(row=r, column=1, value="your_type").font = Font(bold=True)
    g.cell(row=r, column=2, value="meaning (check in this order: the first that fits)").font = Font(
        bold=True
    )
    for code, meaning in CHOICES:
        r += 1
        g.cell(row=r, column=1, value=code)
        g.cell(row=r, column=2, value=meaning).alignment = Alignment(wrap_text=True)
    c = wb.create_sheet("Check")
    for j, name in enumerate(CHECK_COLUMNS, 1):
        c.cell(row=1, column=j, value=name).font = Font(bold=True)
    widths = {"A": 6, "B": 12, "C": 70, "D": 26, "E": 32, "F": 20, "G": 8, "H": 50}
    for col, w in widths.items():
        c.column_dimensions[col].width = w
    for i, rem in enumerate(chosen, 1):
        c.cell(row=i + 1, column=1, value=i)
        c.cell(row=i + 1, column=2, value=rem.wiki)
        cell = c.cell(row=i + 1, column=3, value=rem.link())
        cell.hyperlink = rem.link()
        cell.font = Font(color="0563C1", underline="single")
        c.cell(row=i + 1, column=4, value=tag_text(rem.tag))
        c.cell(row=i + 1, column=5, value=site(rem.url))
    last = len(chosen) + 1
    types = DataValidation(type="list", formula1='"' + ",".join(TYPES) + '"', allow_blank=True)
    sure = DataValidation(type="list", formula1='"yes,no"', allow_blank=True)
    c.add_data_validation(types)
    c.add_data_validation(sure)
    types.add(f"F2:F{last}")
    sure.add(f"G2:G{last}")
    c.freeze_panes = "A2"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def write_key(chosen: list[Removal], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(KEY_COLUMNS))
        w.writeheader()
        for i, r in enumerate(chosen, 1):
            w.writerow(
                {
                    "row": i,
                    "wiki": r.wiki,
                    "page_id": r.page_id,
                    "rev_id": r.rev_id if r.rev_id is not None else "",
                    "url": r.url,
                    "source": r.source,
                    "rule_type": r.rule_type,
                }
            )


def read_labels(path: Path) -> dict[int, dict[str, str]]:
    """The person's columns of the "Check" sheet, by row number."""
    from openpyxl import load_workbook

    ws = load_workbook(path, read_only=True)["Check"]
    rows = ws.iter_rows(values_only=True)
    head = [str(x) for x in next(rows)]
    out = {}
    for values in rows:
        rec = dict(zip(head, values, strict=False))
        if rec.get("row") is None:
            continue
        out[int(rec["row"])] = {
            k: str(rec.get(k) or "").strip() for k in ("your_type", "sure", "note")
        }
    return out


def kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Cohen's kappa of (rule, person) labels."""
    n = len(pairs)
    if not n:
        return None
    po = sum(a == b for a, b in pairs) / n
    ra = Counter(a for a, _ in pairs)
    rb = Counter(b for _, b in pairs)
    pe = sum(ra[k] * rb[k] for k in set(ra) | set(rb)) / (n * n)
    return None if pe == 1 else round((po - pe) / (1 - pe), 3)


def _agreement(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    """Counts, kappa, agreement by the rules' type and by the person's, and the confusion."""
    return {
        "labelled": len(pairs),
        "agree": sum(a == b for a, b in pairs),
        "share": round(sum(a == b for a, b in pairs) / len(pairs), 3) if pairs else None,
        "kappa": kappa(pairs),
        "by_rule_type": {
            t: {
                "labelled": sum(a == t for a, _ in pairs),
                "agree": sum(a == b == t for a, b in pairs),
            }
            for t in RULE_TYPES
        },
        "by_person_type": {
            t: {
                "labelled": sum(b == t for _, b in pairs),
                "agree": sum(a == b == t for a, b in pairs),
            }
            for t in TYPES
        },
        "confusion": {f"{a} -> {b}": c for (a, b), c in sorted(Counter(pairs).items())},
    }


def score(
    labels: dict[int, dict[str, str]],
    key: list[dict[str, Any]],
    exclude: set[int] | frozenset[int] = frozenset(),
) -> dict[str, Any]:
    """Agreement between the rules' types and the person's labels (labelled rows only), for
    every row and for the rows marked sure; rows in ``exclude`` are left out."""
    pairs = []
    sure_pairs = []
    for k in key:
        row = int(k["row"])
        if row in exclude:
            continue
        lab = labels.get(row, {})
        mine = lab.get("your_type", "")
        if not mine:
            continue
        pairs.append((k["rule_type"], mine))
        if lab.get("sure", "").lower() == "yes":
            sure_pairs.append((k["rule_type"], mine))
    return {
        "rows": len(key),
        "rows_left_out": sorted(exclude),
        "all": _agreement(pairs),
        "sure": _agreement(sure_pairs),
        "person_not_removed": sum(b == "not_removed" for _, b in pairs),
        "labels_outside_the_choices": sorted({b for _, b in pairs if b not in TYPES}),
    }


#: The fresh check's two pools: links a monthly snapshot holds, and the English filter route's
#: links that no snapshot holds.
POOLS = ("snapshot", "filter_route")


def draw_cells(
    removals: Iterable[Removal],
    cells: dict[tuple[str, str], int],
    seed: int,
    exclude: set[tuple[str, int, int | None, str]] | frozenset = frozenset(),
) -> list[Removal]:
    """A sample with a fixed number from each (pool, type) cell, leaving out ``exclude``
    (wiki, page id, removing revision, URL), in shuffled order (the order shows no type)."""
    by_cell: dict[tuple[str, str], list[Removal]] = {c: [] for c in cells}
    for r in sorted(removals, key=lambda r: (r.wiki, r.page_id, r.rev_id or 0, r.url)):
        cell = (r.source, r.rule_type)
        if cell in by_cell and openable(r) and (r.wiki, r.page_id, r.rev_id, r.url) not in exclude:
            by_cell[cell].append(r)
    short = {c: (len(by_cell[c]), n) for c, n in cells.items() if len(by_cell[c]) < n}
    if short:
        raise ValueError(f"cells with fewer removals than planned: {short}")
    rng = random.Random(seed)
    chosen = [r for c in cells for r in rng.sample(by_cell[c], cells[c])]
    rng.shuffle(chosen)
    return chosen


def population_cells(removals: Iterable[Removal]) -> dict[str, int]:
    """The typed, openable removals by ``pool|type``: the weights of the overall figure."""
    c = Counter(f"{r.source}|{r.rule_type}" for r in removals if openable(r))
    return dict(sorted(c.items()))


def score_fresh(
    labels: dict[int, dict[str, str]],
    key: list[dict[str, Any]],
    population: dict[str, int],
) -> dict[str, Any]:
    """The fresh check's agreement: all rows and rows marked sure (by type, with counts, and
    kappa), each pool, and an overall share weighted by the population's (pool, type) cells.

    The weighted share is the sum over the sampled cells of the cell's share of the population
    times its agreement in the sample; cells with no labelled row are left out and the weights
    of the others renormalized (``population_covered`` says how much of the population the
    labelled cells hold)."""
    base = score(labels, key)
    by_pool: dict[str, Any] = {}
    for pool in POOLS:
        rows = [k for k in key if k.get("source") == pool]
        by_pool[pool] = score(labels, rows)
    cells: dict[str, dict[str, int]] = {}
    for k in key:
        mine = labels.get(int(k["row"]), {}).get("your_type", "")
        if not mine:
            continue
        cell = cells.setdefault(f"{k['source']}|{k['rule_type']}", {"labelled": 0, "agree": 0})
        cell["labelled"] += 1
        cell["agree"] += mine == k["rule_type"]
    total = sum(population.values())
    covered = sum(population.get(c, 0) for c in cells)
    weighted = None
    if covered:
        weighted = round(
            sum(
                population.get(c, 0) / covered * v["agree"] / v["labelled"]
                for c, v in cells.items()
            ),
            3,
        )
    base["by_pool"] = {p: {"all": v["all"], "sure": v["sure"]} for p, v in by_pool.items()}
    base["weighted"] = {
        "share": weighted,
        "population": total,
        "population_covered": round(covered / total, 4) if total else None,
        "cells": {c: {"population": population.get(c, 0), **v} for c, v in sorted(cells.items())},
    }
    return base
