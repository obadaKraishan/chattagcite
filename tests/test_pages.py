"""Page ids to namespaces and titles (fake API, no network)."""

from pathlib import Path

from chattagcite import backfill, pages


class Fake:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def action(self, host, params):
        self.calls.append(params)
        ids = [int(x) for x in params["pageids"].split("|")]
        out = []
        for i in ids:
            if i == 3:
                out.append({"pageid": 3, "missing": True})
            elif i == 4:
                out.append({"pageid": 4, "ns": 2, "title": "User:Someone"})
            elif i == 5:
                continue  # not answered
            else:
                out.append({"pageid": i, "ns": 0, "title": f"Page {i}", "redirect": i == 2})
        return {"query": {"pages": out}}


def test_lookup_keeps_no_user_titles_and_resumes(tmp_path: Path) -> None:
    fake = Fake()
    assert pages.lookup(fake, "xxwiki", "xx.wikipedia.org", [1, 2, 3, 4, 5], tmp_path) == 1
    lines = {e["page_id"]: e for e in backfill.read_manifest(tmp_path / "xxwiki.jsonl")}
    assert lines[1]["title"] == "Page 1" and lines[2]["redirect"]
    assert lines[3]["missing"] and lines[3]["ns"] is None
    assert lines[4]["ns"] == 2 and lines[4]["title"] == ""
    assert lines[5]["missing"]
    assert fake.calls[0]["prop"] == "info"
    assert pages.lookup(fake, "xxwiki", "xx.wikipedia.org", list(range(1, 60)), tmp_path) == 2
    assert len(backfill.read_manifest(tmp_path / "xxwiki.jsonl")) == 59


def test_tagged_page_ids_and_hosts(tmp_path: Path) -> None:
    row = {
        "wiki": "xxwiki",
        "run": "20260301",
        "el_id": 1,
        "page_id": 9,
        "url": "u",
        "host": "h",
        "tags": "chatgpt",
        "placement": "first_param",
        "wrapper": "none",
        "exact_case": True,
    }
    backfill.write_parquet_once([row], tmp_path / "20260301" / "xxwiki.parquet")
    backfill.append_manifest(
        tmp_path / "20260301" / "manifest.jsonl",
        {"wiki": "xxwiki", "status": "ok", "rows_tagged": 1},
    )
    backfill.append_manifest(
        tmp_path / "20260301" / "manifest.jsonl",
        {"wiki": "yywiki", "status": "ok", "rows_tagged": 0},
    )
    assert pages.tagged_page_ids(tmp_path) == {"xxwiki": {9}}
    ed = tmp_path / "e.csv"
    ed.write_text("dbname,code,host,closed\nxxwiki,xx,xx.wikipedia.org,False\n")
    assert pages.hosts(ed) == {"xxwiki": "xx.wikipedia.org"}
