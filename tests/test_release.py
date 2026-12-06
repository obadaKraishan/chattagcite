"""The release pack on invented tables: what is public, what is counted, the checks, the bytes
and the Kaggle folder. No real page, link or account."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from chattagcite import release, tables
from chattagcite.models import link_id
from chattagcite.privacy import names_by_host

NAMES = release.hidden_names(Path("/nonexistent"), Path("/nonexistent")) | names_by_host(
    {"en.wikipedia.org": ["Zzuser", "Zzproject"]}
)
NAMES = {h: v | {"project", "project talk", "zzproject"} for h, v in NAMES.items()}
T = datetime(2026, 5, 2, 13, 14, tzinfo=timezone.utc)
URL = "https://a.example/x?utm_source=chatgpt.com"


def _link(page: int, ns: int, url: str = URL, **kw) -> dict:
    row = {
        "link_id": link_id("zzwiki", page, url), "wiki": "zzwiki", "page_id": page,
        "namespace": ns, "title": f"Zz {page}", "url": url, "host": "a.example",
        "tag": "chatgpt", "first_seen": date(2026, 3, 1), "last_seen": date(2026, 12, 1),
        "snapshots": 10, "survived_to_first_snapshot": False, "status": "present",
        "page_exists": True, "add_status": "found", "added_rev_id": 1000 + page, "added_at": T,
        "added_before_tag": False, "remove_status": None, "removed_rev_id": None,
        "removed_at": None, "removal_type": None, "removed_by_bot": None,
        "views_while_present": 5,
    }  # fmt: skip
    row.update(kw)
    return row


def write_tables(d: Path) -> Path:
    d.mkdir(parents=True)
    gone = dict(status="gone", remove_status="found", removed_rev_id=2001,
                removed_at=datetime(2026, 6, 3, 1, 2, tzinfo=timezone.utc),
                removal_type="tag_stripped", removed_by_bot="yes")  # fmt: skip
    links = [
        _link(1, 0), _link(2, 0, **gone), _link(3, 1), _link(4, 4), _link(5, 5),
        _link(6, 0, url="https://en.wikipedia.org/wiki/Zzproject:Someone?utm_source=chatgpt.com"),
        _link(7, 0, url="https://xx.wikipedia.org/wiki/Qq:Someone?utm_source=chatgpt.com"),
    ]  # fmt: skip
    snaps = [
        {"snapshot": date(2026, 12, 1), "wiki": "zzwiki", "page_id": r["page_id"],
         "namespace": r["namespace"], "title": r["title"], "url": r["url"], "host": "a.example",
         "tag": "chatgpt", "placement": "first_param", "wrapper": "none", "exact_case": True,
         "el_id": 10 + r["page_id"], "page_exists": True}
        for r in links
    ]  # fmt: skip
    filt = [
        {"rev_id": 3000 + i, "timestamp": T, "page_id": 10 + i, "namespace": ns,
         "title": f"Zz {i}", "created_page": False, "url": URL, "host": "a.example",
         "tag": "chatgpt", "placement": "first_param", "wrapper": "none", "filter_action": "tag",
         "in_change_tag": True, "reached_snapshot": False, "added_before_tag": False,
         "remove_status": "found", "removed_rev_id": 4000 + i, "removed_at": T,
         "removal_type": "revert", "removed_by_bot": "no"}
        for i, ns in enumerate([0, 0, 118])
    ]  # fmt: skip
    filt.append({**filt[0], "rev_id": None, "page_id": None, "namespace": 2, "title": "",
                 "removed_rev_id": None, "removed_at": None, "removed_by_bot": None})  # fmt: skip
    counts = [
        {"snapshot": date(2026, 12, 1), "wiki": "zzwiki", "tag": "chatgpt", "namespace": ns,
         "links": 2, "pages": 1, "hosts": 1, "new_links": None, "removed_links": None,
         "all_links": 100}
        for ns in (0, 2, 4, None)
    ]  # fmt: skip
    regimes = [{"regime_id": "zz", "chatbot": "Zz", "tag": "chatgpt", "start": date(2024, 1, 1),
                "end": None, "change": "Zz.", "source_url": "https://zz.example",
                "source_title": "Zz", "source_kind": "primary", "note": ""}]  # fmt: skip
    rules = [{"wiki": "zzwiki", "rule_kind": "edit_filter", "rule_id": "1",
              "description": "Zz", "actions": "tag", "enabled": True, "last_edit": T,
              "mentions": "utm_source", "tag_in_pattern": True, "matched_by": "pattern",
              "hits": 3, "url": "https://zz.wikipedia.org/wiki/Special:AbuseFilter/1",
              "read_on": date(2026, 12, 5)}]  # fmt: skip
    for name, rows in (("links", links), ("link_snapshots", snaps), ("counts", counts),
                       ("enwiki_filter_additions", filt), ("regimes", regimes),
                       ("edition_rules", rules)):  # fmt: skip
        pq.write_table(pa.Table.from_pylist(rows, schema=tables.arrow_schema(name)),
                       d / f"{name}.parquet")  # fmt: skip
    return d


def facts() -> dict:
    agree = {"agree": 9, "labelled": 10, "kappa": 0.9,
             "confusion": {"section_removed -> citation_removed": 1}}  # fmt: skip
    hc = {"all": agree, "sure": agree}
    return {
        "last_snapshot": "2026-12-01", "first_snapshot": "2026-03-01", "editions_read": 1,
        "first_snapshot_by_group": {
            "enwiki": "2026-06-01", "big": "2026-05-01", "rest": "2026-03-01",
        },
        "last_snapshot_links": 8, "last_snapshot_by_group": {"articles": 2, "user": 2},
        "last_snapshot_editions": 1, "article_links": 3, "articles": 3, "article_editions": 1,
        "article_links_gone": 1, "article_links_dated": 3, "dated_survived": 1,
        "dated_added_after_first": 2, "removals_by_edition": {"zzwiki": {"tag_stripped": 1}},
        "removals_all": {"tag_stripped": 1}, "route_no_snapshot": 2, "route_types": {"revert": 2},
        "numbers": {}, "series": [], "deletion_correction": [], "time_to_removal": {},
        "handcheck": hc, "handcheck_without_exposed": hc, "handcheck_in_sample": hc,
        "handcheck_fresh": None, "views": {}, "stream": None, "regimes": [],
        "rules": {"kept": 1, "editions_read": 1, "hidden_editions": ["zzwiki"], "meta_rules": 1},
        "rule_editions": ["zzwiki"],
    }  # fmt: skip


def build(tmp_path: Path, name: str = "pack") -> Path:
    tdir = tmp_path / "tables"
    if not tdir.exists():
        write_tables(tdir)
    out = tmp_path / "release" / name
    release.build(tdir, out, "0.0.1", facts(), NAMES, None, date(2026, 12, 6))
    return out


def test_public_tables_have_no_revision_id_no_time_and_no_hidden_page(tmp_path: Path) -> None:
    pack = build(tmp_path)
    assert release.check(pack) == []
    links = pq.read_table(pack / "data/links.parquet")
    assert "added_rev_id" not in links.column_names and "removed_rev_id" not in links.column_names
    assert links.schema.field("added_on").type == pa.date32()
    assert sorted(links["page_id"].to_pylist()) == [1, 2, 3]  # 4, 5 hidden; 6, 7 point at hidden
    assert links.filter(pa.compute.equal(links["page_id"], 2))["removed_on"][0].as_py() == date(
        2026, 6, 3
    )
    # the bot mark is public beside the removal type, in links, the start-here file and the
    # filter route's table, and described in fields.csv and the codebook
    names = links.column_names
    assert names.index("removed_by_bot") == names.index("removal_type") + 1
    assert links.filter(pa.compute.equal(links["page_id"], 2))["removed_by_bot"][0].as_py() == "yes"
    assert "removed_by_bot" in (pack / "00_start_here.csv").read_text().splitlines()[0]
    assert (
        "removed_by_bot"
        in pq.read_table(pack / "data/enwiki_filter_additions.parquet").column_names
    )
    assert (pack / "fields.csv").read_text().count("removed_by_bot") == 2
    assert "removed_by_bot,yes," in (pack / "codebook.csv").read_text()
    filt = pq.read_table(pack / "data/enwiki_filter_additions.parquet")
    assert "rev_id" not in filt.column_names and "timestamp" not in filt.column_names
    assert set(filt["namespace"].to_pylist()) == {0, 118}
    m = json.loads((pack / "manifest.json").read_text())
    assert m["counted_not_listed"]["links"] == {
        "namespace_4": 1, "namespace_5": 1, "url_to_hidden_page": 2,
    }  # fmt: skip
    assert m["counted_not_listed"]["enwiki_filter_additions"] == {"namespace_2": 1}
    card = (pack / "README.md").read_text()
    assert card.index("## Start here") < card.index("## What a tag is")
    assert release.TRACE in card and "DRAFT" in card and release.STRIPPED in card
    assert not (pack / "facts.json").exists() and release.facts_path(pack).exists()


def test_check_fails_on_a_revision_id_a_time_or_a_hidden_row(tmp_path: Path) -> None:
    good = pa.table({"namespace": [0], "url": [URL], "added_on": [date(2026, 1, 1)]})
    assert release.table_problems("links", good) == []
    rev = good.append_column("removed_rev_id", pa.array([5]))
    assert any("revision id" in p for p in release.table_problems("links", rev))
    ts = good.append_column("added_at", pa.array([T]))
    assert any("finer than a day" in p for p in release.table_problems("links", ts))
    text = good.append_column("added", pa.array(["2026-01-01T03:04:05Z"]))
    assert any("as text" in p for p in release.table_problems("links", text))
    for ns in (2, 3, 4, 5):
        bad = pa.table({"namespace": [ns], "url": [URL]})
        assert any("namespaces 2 to 5" in p for p in release.table_problems("link_snapshots", bad))
    person = good.append_column("user_text", pa.array(["Zz"]))
    assert any("person" in p for p in release.table_problems("links", person))
    # a pack whose data file was changed fails its manifest check
    pack = build(tmp_path)
    (pack / "data/regimes.parquet").write_bytes(b"x")
    with pytest.raises(Exception):  # noqa: B017 - the Parquet is no longer readable
        release.check(pack)


def test_hidden_targets() -> None:
    assert release.hidden_target("https://en.wikipedia.org/wiki/Zzuser:Me?utm_source=x", NAMES)
    assert release.hidden_target("https://en.wikipedia.org/wiki/Project:Me?utm_source=x", NAMES)
    assert release.hidden_target("https://xx.wikipedia.org/wiki/Qq:Me?utm_source=x", NAMES)
    assert not release.hidden_target("https://en.wikipedia.org/wiki/Zz_article?utm_source=x", NAMES)
    assert not release.hidden_target(URL, NAMES)


def test_same_rows_same_bytes(tmp_path: Path) -> None:
    a, b = build(tmp_path, "a"), build(tmp_path, "b")
    ma = {f["path"]: f["sha256"] for f in json.loads((a / "manifest.json").read_text())["files"]}
    mb = {f["path"]: f["sha256"] for f in json.loads((b / "manifest.json").read_text())["files"]}
    assert ma == mb
    with pytest.raises(FileExistsError):
        build(tmp_path, "a")


def test_kaggle_folder_has_no_readme_no_cover_and_no_image_key(tmp_path: Path) -> None:
    pack = build(tmp_path)
    folder = tmp_path / "kaggle"
    names = release.kaggle(pack, folder)
    assert names[0] == release.START_CSV
    assert release.kaggle_check(folder) == []
    files = {p.name for p in folder.iterdir()}
    assert "README.md" not in files and not any(f.endswith(".png") for f in files)
    meta = json.loads((folder / release.KAGGLE_METADATA).read_text())
    assert "image" not in meta and meta["isPrivate"] is True
    (folder / "cover.png").write_bytes(b"x")
    meta["image"] = "cover.png"
    (folder / release.KAGGLE_METADATA).write_text(json.dumps(meta))
    problems = release.kaggle_check(folder)
    assert any("cover" in p for p in problems) and any("image key" in p for p in problems)


def test_card_problems() -> None:
    assert release.card_problems("", draft=True)
    text = "## Start here\n" + "\n".join(f"## {h}" for h in release.CARD_HEADINGS[1:])
    text += f"\nDRAFT {release.TRACE} {release.STRIPPED} No language model produced any value."
    assert release.card_problems(text, draft=True) == []
    assert any("DRAFT" in p for p in release.card_problems(text, draft=False))


def test_zenodo_doi_only_once_the_repository_is_public() -> None:
    from chattagcite.card import card_text

    rows = {t: 0 for t in release.TABLES}
    base = {"rows": rows, "hidden": {}, "version": "0.0.1", "start_rows": 0, "draft": False}
    f = {**facts(), **base, "doi": None, "sizes": {}}
    closed = card_text({**f, "repo_public": False})
    opened = card_text({**f, "repo_public": True})
    assert release.ZENODO_CONCEPT_DOI not in closed and release.REPO_URL not in closed
    assert release.ZENODO_CONCEPT_DOI in opened and release.REPO_URL in opened
    assert f"[Data set]. Hugging Face. {release.HF_URL}\n" in opened  # the data's own: no DOI
    cff = release.dataset_citation("0.0.1", "2026-12-06", None, True)
    assert release.ZENODO_CONCEPT_DOI in cff and "\ndoi:" not in cff and "type: dataset" in cff
    k = release.kaggle_description({**f, "repo_public": True})
    assert release.REPO_URL in k and release.ZENODO_CONCEPT_DOI in k
    assert release.REPO_URL not in release.kaggle_description({**f, "repo_public": False})
