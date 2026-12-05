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
        "in_first_snapshot": True,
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
    assert sizes == {"snapshots": 2, "link_snapshots": 3, "links": 2, "counts": 5, "regimes": 5}
    links = {r["page_id"]: r for r in tables.read(tmp_path / "tables" / "links.parquet")}
    assert links[10]["status"] == "present" and links[10]["snapshots"] == 2
    assert links[10]["in_first_snapshot"] and links[10]["title"] == "Ten"
    assert links[30]["namespace"] == 0 and links[30]["title"] == "Thirty"
    assert not links[30]["page_exists"] and links[10]["page_exists"]
    assert not links[30]["in_first_snapshot"]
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
