"""The table models, the validator, the builders and the Parquet files (invented rows only)."""

from datetime import date, datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from pydantic import ValidationError

from chattagcite import backfill, models, tables


def snap_row(**kw):
    row = {
        "snapshot": date(2026, 3, 1),
        "wiki": "xxwiki",
        "page_id": 10,
        "namespace": 0,
        "title": "Example",
        "url": "https://a.org/?utm_source=chatgpt.com",
        "host": "a.org",
        "tag": "chatgpt",
        "placement": "first_param",
        "wrapper": "none",
        "exact_case": True,
        "el_id": 5,
        "page_exists": True,
    }
    row.update(kw)
    return row


def test_models_refuse_unknown_fields_user_pages_and_bad_values() -> None:
    assert tables.validate("link_snapshots", [snap_row()])[0].page_id == 10
    with pytest.raises(tables.TableError, match="extra"):
        tables.validate("link_snapshots", [snap_row(user="someone")])
    with pytest.raises(tables.TableError, match="namespace 2 or 3"):
        tables.validate("link_snapshots", [snap_row(namespace=2, title="User:X")])
    with pytest.raises(tables.TableError, match="namespace 2 or 3"):
        tables.validate("link_snapshots", [snap_row(namespace=3, title="")])
    with pytest.raises(tables.TableError, match="unknown"):
        tables.validate("link_snapshots", [snap_row(tag="chatgpt|bard")])
    with pytest.raises(tables.TableError, match="duplicate key"):
        tables.validate("link_snapshots", [snap_row(), snap_row(el_id=6)])
    row = tables.validate("link_snapshots", [snap_row()])[0]
    with pytest.raises(ValidationError):  # frozen
        row.page_id = 11  # type: ignore[misc]
    assert not models.FORBIDDEN_COLUMNS & {
        f for m in models.TABLES.values() for f in m.model_fields
    }


def test_link_and_count_checks() -> None:
    good = {
        "link_id": models.link_id("xxwiki", 10, "https://a.org/"),
        "wiki": "xxwiki",
        "page_id": 10,
        "namespace": 0,
        "title": "T",
        "url": "https://a.org/",
        "host": "a.org",
        "tag": "copilot",
        "first_seen": date(2026, 3, 1),
        "last_seen": date(2026, 4, 1),
        "snapshots": 2,
        "survived_to_first_snapshot": True,
        "status": "gone",
        "page_exists": True,
    }
    assert tables.validate("links", [good])
    with pytest.raises(tables.TableError, match="link_id"):
        tables.validate("links", [{**good, "url": "https://b.org/"}])
    with pytest.raises(tables.TableError, match="before"):
        tables.validate("links", [{**good, "last_seen": date(2026, 2, 1)}])
    count = {
        "snapshot": date(2026, 3, 1),
        "wiki": "xxwiki",
        "tag": "openai",
        "namespace": 2,
        "links": 1,
        "pages": 2,
        "hosts": 1,
        "all_links": 9,
    }
    with pytest.raises(tables.TableError, match="cannot exceed"):
        tables.validate("counts", [count])
    assert tables.validate("counts", [{**count, "pages": 1}])


def raw(run: str, page: int, url: str, tag: str = "chatgpt", el: int = 1) -> dict:
    return {
        "wiki": "xxwiki",
        "run": run,
        "el_id": el,
        "page_id": page,
        "url": url,
        "host": "a.org",
        "tags": tag,
        "placement": "first_param",
        "wrapper": "none",
        "exact_case": True,
    }


def test_builders_end_to_end(tmp_path: Path) -> None:
    out = tmp_path / "raw"
    u1, u2 = "https://a.org/1?utm_source=chatgpt.com", "https://a.org/2?utm_source=openai"
    files = {
        "20260301": [raw("20260301", 10, u1), raw("20260301", 20, u1, el=2)],
        "20260401": [raw("20260401", 10, u1), raw("20260401", 30, u2, "openai", 3)],
    }
    for run, rows in files.items():
        backfill.write_parquet_once(rows, out / run / "xxwiki.parquet")
        backfill.append_manifest(
            out / run / "manifest.jsonl",
            {
                "wiki": "xxwiki",
                "run": run,
                "status": "ok",
                "url": f"https://dumps.wikimedia.org/xxwiki/{run}/f.gz",
                "bytes": 100,
                "sha1": "a" * 40,
                "sha1_ok": True,
                "dump_completed": f"{run[:4]}-{run[4:6]}-01 03:04:05",
                "rows_total": 50,
                "rows_tagged": len(rows),
                "where": "mac",
            },
        )
    pages_dir = tmp_path / "pages"
    backfill.append_manifest(
        pages_dir / "xxwiki.jsonl", {"wiki": "xxwiki", "page_id": 10, "ns": 0, "title": "Ten"}
    )
    backfill.append_manifest(
        pages_dir / "xxwiki.jsonl", {"wiki": "xxwiki", "page_id": 20, "ns": 2, "title": ""}
    )
    # page 30 no longer exists; a page dump gives its namespace (user page: dropped)
    backfill.append_manifest(
        pages_dir / "xxwiki.jsonl",
        {"wiki": "xxwiki", "page_id": 30, "ns": None, "title": "", "missing": True},
    )
    import pyarrow as pa

    dumps = tmp_path / "pages_dump"
    (dumps / "20260401").mkdir(parents=True)
    pq.write_table(
        pa.Table.from_pylist([{"page_id": 30, "namespace": 0, "title": "Thirty"}]),
        dumps / "20260401" / "xxwiki.parquet",
    )
    sizes = tables.build_all(out, pages_dir, tmp_path / "nofilter", tmp_path / "tables", dumps)
    assert sizes == {"snapshots": 2, "link_snapshots": 3, "links": 2, "counts": 5, "regimes": 6}
    links = {r["page_id"]: r for r in tables.read(tmp_path / "tables" / "links.parquet")}
    assert links[10]["status"] == "present" and links[10]["snapshots"] == 2
    assert links[10]["survived_to_first_snapshot"] and links[10]["title"] == "Ten"
    assert links[30]["namespace"] == 0 and links[30]["title"] == "Thirty"
    assert not links[30]["page_exists"] and links[10]["page_exists"]
    assert not links[30]["survived_to_first_snapshot"]
    assert 20 not in links  # a user page: counted, never listed
    counts = tables.read(tmp_path / "tables" / "counts.parquet")
    user = [c for c in counts if c["namespace"] == 2]
    assert [(c["snapshot"].month, c["links"], c["removed_links"]) for c in user] == [
        (3, 1, None),
        (4, 0, 1),
    ]
    art = [c for c in counts if c["namespace"] == 0 and c["snapshot"].month == 4]
    assert art[0]["new_links"] == 0 and art[0]["removed_links"] == 0 and art[0]["all_links"] == 50
    schema = pq.read_schema(tmp_path / "tables" / "snapshots.parquet")
    assert str(schema.field("dump_completed_at").type) == "timestamp[ms, tz=UTC]"
    assert tables.main(["validate", str(tmp_path / "tables")]) == 0


def test_filter_additions() -> None:
    compare = [
        {
            "rev_id": 100,
            "status": "ok",
            "timestamp": "2025-04-01T00:00:00Z",
            "page_id": 7,
            "namespace": 0,
            "title": "P",
            "added": [
                {
                    "url": "https://a.org/?utm_source=chatgpt.com",
                    "host": "a.org",
                    "tag": "chatgpt",
                    "placement": "first_param",
                    "wrapper": "none",
                }
            ],
        },
        {
            "rev_id": 101,
            "status": "created",
            "timestamp": "2025-08-01T00:00:00Z",
            "page_id": 8,
            "namespace": 2,
            "title": "",
            "added": [
                {
                    "url": "https://b.org/?utm_source=openai",
                    "host": "b.org",
                    "tag": "openai",
                    "placement": "first_param",
                    "wrapper": "none",
                }
            ]
            * 2,
        },
        {"rev_id": 102, "status": "not_public", "added": []},
    ]
    abuselog = [{"revid": 100, "result": ""}, {"revid": 101, "result": "tag"}]
    rows = tables.build_filter_additions(compare, abuselog, {101})
    assert len(rows) == 2
    assert rows[0]["filter_action"] == "log_only" and not rows[0]["in_change_tag"]
    assert rows[1]["rev_id"] is None and rows[1]["page_id"] is None and rows[1]["created_page"]
    valid = tables.validate("enwiki_filter_additions", rows)
    assert valid[0].timestamp == datetime(2025, 4, 1, tzinfo=timezone.utc)
    with pytest.raises(tables.TableError, match="revision id"):
        tables.validate("enwiki_filter_additions", [{**rows[1], "rev_id": 101}])


def test_regimes_are_valid_and_sourced() -> None:
    regs = tables.validate("regimes", tables.REGIMES)
    assert {r.source_kind for r in regs} == {"primary", "secondary"}
    assert all(r.source_url.startswith("https://") for r in regs)


def test_unknown_namespace_is_counted_not_listed() -> None:
    rows = [raw("20260301", 50, "https://a.org/?utm_source=chatgpt.com")]
    pages = {("xxwiki", 50): {"wiki": "xxwiki", "page_id": 50, "ns": None, "missing": True}}
    assert tables.build_link_snapshots(rows, pages) == []
    snaps = [{"wiki": "xxwiki", "snapshot": date(2026, 3, 1), "rows_total": 9}]
    (count,) = tables.build_counts(rows, pages, snaps)
    assert count["namespace"] is None and count["links"] == 1


def test_user_page_urls_are_counted_never_listed() -> None:
    from chattagcite import privacy

    names = privacy.names_by_host({"en.wikipedia.org": ["User", "User talk"]})
    user_url = "https://en.wikipedia.org/wiki/User:Zz_invented?utm_source=chatgpt.com"
    with pytest.raises(tables.TableError, match="user page"):
        tables.validate("link_snapshots", [snap_row(url=user_url)], names)
    with pytest.raises(tables.TableError, match="names unknown"):
        tables.validate(
            "link_snapshots",
            [snap_row(url="https://de.wikipedia.org/wiki/Benutzer:Zz?utm_source=chatgpt.com")],
            names,
        )
    raw = {
        "run": "20260301",
        "wiki": "xxwiki",
        "page_id": 10,
        "url": user_url,
        "host": "en.wikipedia.org",
        "tags": "chatgpt",
        "placement": "first_param",
        "wrapper": "none",
        "exact_case": True,
        "el_id": 5,
    }
    pages = {("xxwiki", 10): {"ns": 0, "title": "T"}}
    assert tables.build_link_snapshots([raw], pages, names) == []
    assert len(tables.build_link_snapshots([raw], pages)) == 1
    compare = [
        {
            "rev_id": 7,
            "status": "ok",
            "timestamp": "2026-03-02T00:00:00Z",
            "page_id": 10,
            "namespace": 0,
            "title": "T",
            "added": [
                {
                    "url": user_url,
                    "host": "en.wikipedia.org",
                    "tag": "chatgpt",
                    "placement": "first_param",
                    "wrapper": "none",
                }
            ],
        }
    ]
    assert tables.build_filter_additions(compare, [], set(), names) == []


def _link(**kw):
    row = {
        "link_id": models.link_id("xxwiki", 10, "https://a.org/x?utm_source=chatgpt.com"),
        "wiki": "xxwiki",
        "page_id": 10,
        "namespace": 0,
        "title": "T",
        "url": "https://a.org/x?utm_source=chatgpt.com",
        "host": "a.org",
        "tag": "chatgpt",
        "first_seen": date(2026, 4, 1),
        "last_seen": date(2026, 5, 1),
        "snapshots": 2,
        "survived_to_first_snapshot": False,
        "status": "gone",
        "page_exists": True,
    }
    row.update(kw)
    return row


def test_history_and_views_fill_links(tmp_path: Path) -> None:
    import json

    hist = tmp_path / "results.jsonl"
    key = _link()["link_id"]
    res = {
        "key": key,
        "add_status": "found",
        "added_rev": 5,
        "added_at": "2026-03-10T08:00:00Z",
        "remove_status": "found",
        "removed_rev": 9,
        "removed_at": "2026-05-03T08:00:00Z",
        "removal_type": "tag_stripped",
    }
    hist.write_text(json.dumps({"wiki": "xxwiki", "page_id": 10, "results": [res]}) + "\n")
    views = tmp_path / "series.jsonl"
    views.write_text(
        json.dumps(
            {
                "wiki": "xxwiki",
                "page_id": 10,
                "status": "ok",
                "end": "20260504",
                "views": {"20260309": 100, "20260310": 1, "20260502": 2, "20260503": 50},
            }
        )
        + "\n"
    )
    history = tables.read_history(hist)
    series, last = tables.read_views(views)
    [link] = tables.add_history([_link()], history, series, last)
    assert link["removal_type"] == "tag_stripped" and link["views_while_present"] == 3
    assert tables.validate("links", [link])[0].removed_rev_id == 9
    # a present link counts through the last day; an undated one stays empty
    [present] = tables.add_history(
        [_link(status="present", last_seen=date(2026, 5, 1))],
        {key: {**res, "remove_status": "", "removed_rev": None, "removed_at": ""}},
        series,
        last,
    )
    assert present["views_while_present"] == 53 and present.get("removal_type") is None
    [undated] = tables.add_history(
        [_link()], {key: {**res, "added_rev": None, "added_at": ""}}, series, last
    )
    assert undated.get("views_while_present") is None
    assert tables.read_history(tmp_path / "none.jsonl") == {}
    assert tables.read_views(tmp_path / "none.jsonl") == ({}, None)


def test_link_validators_for_history_columns() -> None:
    with pytest.raises(tables.TableError, match="no removal"):
        tables.validate("links", [_link(status="present", removal_type="revert")])
    with pytest.raises(tables.TableError, match="go together"):
        tables.validate("links", [_link(added_rev_id=5)])
    with pytest.raises(tables.TableError, match="before added_at"):
        tables.validate(
            "links",
            [
                _link(
                    added_rev_id=5,
                    added_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
                    removed_rev_id=4,
                    removed_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
                    removal_type="revert",
                )
            ],
        )
    with pytest.raises(tables.TableError, match="has a type"):
        tables.validate(
            "links",
            [_link(removed_rev_id=4, removed_at=datetime(2026, 4, 1, tzinfo=timezone.utc))],
        )
    with pytest.raises(tables.TableError):
        tables.validate("links", [_link(removal_type="bot_removed")])


def test_filter_history_and_rules(tmp_path: Path) -> None:
    import json

    add = {
        "rev_id": 7,
        "timestamp": datetime(2026, 3, 2, tzinfo=timezone.utc),
        "page_id": 10,
        "namespace": 0,
        "title": "T",
        "created_page": False,
        "url": "https://b.org/y?utm_source=chatgpt.com",
        "host": "b.org",
        "tag": "chatgpt",
        "placement": "first_param",
        "wrapper": "none",
        "filter_action": "tag",
        "in_change_tag": True,
    }
    key = tables.filter_key(7, add["url"])
    hist = {
        key: {
            "remove_status": "found",
            "removed_rev": 8,
            "removed_at": "2026-03-04T00:00:00Z",
            "removal_type": "revert",
        }
    }
    [a] = tables.add_filter_history([dict(add)], [_link(wiki="enwiki")], hist)
    assert a["reached_snapshot"] is False and a["removal_type"] == "revert"
    assert tables.validate("enwiki_filter_additions", [a])[0].removed_rev_id == 8
    rules = tmp_path / "rules.jsonl"
    rules.write_text(
        json.dumps(
            {
                "wiki": "xxwiki",
                "rule_kind": "edit_filter",
                "rule_id": "12",
                "description": "Possible AI citations",
                "actions": "tag",
                "enabled": True,
                "last_edit": "2026-10-27T18:55:01Z",
                "mentions": "utm_source|chatgpt",
                "tag_in_pattern": True,
                "matched_by": "pattern",
                "hits": 3,
                "url": "https://xx.wikipedia.org/wiki/Special:AbuseFilter/12",
                "read_on": "2026-12-05",
            }
        )
        + "\n"
    )
    [rule] = tables.validate("edition_rules", tables.read_rules(rules), names={})
    assert rule.rule_id == "12" and rule.last_edit.year == 2026
    assert tables.read_rules(tmp_path / "none.jsonl") == []


def test_adding_dates_before_the_tag_are_flagged() -> None:
    starts = tables.tag_starts()
    assert starts["chatgpt"] == date(2024, 10, 31) and "openai" not in starts
    early = datetime(2024, 6, 1, tzinfo=timezone.utc)
    assert tables.added_before_tag("chatgpt", early, starts) is True
    assert tables.added_before_tag("chatgpt", datetime(2024, 11, 1, tzinfo=timezone.utc)) is False
    # no start in the regimes: before 2024 is flagged
    assert tables.added_before_tag("copilot", early, starts) is False
    assert tables.added_before_tag("copilot", datetime(2023, 5, 1, tzinfo=timezone.utc)) is True
    # two tags: the earlier start counts (openai has none in the regimes: 2024)
    assert tables.added_before_tag("openai|chatgpt", early, starts) is False
    jan25 = datetime(2025, 1, 1, tzinfo=timezone.utc)
    assert tables.added_before_tag("gemini|chatgpt", jan25, starts) is False
    assert tables.added_before_tag("gemini", jan25, starts) is True
    assert tables.added_before_tag("chatgpt", None) is None
    assert tables.validate("regimes", tables.REGIMES)
