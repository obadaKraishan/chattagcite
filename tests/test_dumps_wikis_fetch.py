"""Dump status parsing, the site matrix, search counts and the documentation fetcher."""

import json
from pathlib import Path
from typing import Any

from chattagcite import dumps, fetch, wikis


class FakeClient:
    """Answers ``action``, ``get_json`` and ``fetch`` from fixed values."""

    def __init__(self, action: Any = None, json_: Any = None, page: bytes = b"") -> None:
        self._action, self._json, self._page = action, json_, page
        self.calls: list = []

    def action(self, host: str, params: dict) -> Any:
        self.calls.append((host, params))
        return self._action

    def get_json(self, url: str, params: Any = None) -> Any:
        self.calls.append(url)
        return self._json

    def fetch(self, url: str, method: str = "GET") -> tuple:
        self.calls.append(url)
        return (200 if self._page else 404), self._page, {"Content-Type": "text/html"}


STATUS = {
    "jobs": {
        "externallinkstable": {
            "status": "done",
            "updated": "2026-12-02 00:33:31",
            "files": {
                "tnwiki-20261201-externallinks.sql.gz": {
                    "size": 1985912,
                    "url": "/tnwiki/20261201/tnwiki-20261201-externallinks.sql.gz",
                    "sha1": "c3",
                }
            },
        }
    }
}


def test_links_file_and_index() -> None:
    lf = dumps.links_file("tnwiki", STATUS)
    assert lf is not None
    assert (lf.run, lf.size, lf.status) == ("20261201", 1985912, "done")
    assert lf.url.startswith("https://dumps.wikimedia.org/tnwiki/20261201/")
    assert dumps.links_file("x", {"jobs": {}}) is None
    waiting = {"jobs": {"externallinkstable": {"status": "waiting", "files": {}}}}
    lf2 = dumps.links_file("x", waiting)
    assert lf2 is not None and lf2.size is None and lf2.status == "waiting"
    index = {"wikis": {"tnwiki": STATUS, "other": {"jobs": {}}}}
    assert list(dumps.from_index(index)) == ["tnwiki"]


def test_runs_and_run_status() -> None:
    page = b'<a href="20261101/">20261101/</a><a href="20261201/">x</a><a href="latest/">'
    assert dumps.runs(FakeClient(page=page), "tnwiki") == ["20261101", "20261201"]  # type: ignore[arg-type]
    assert dumps.runs(FakeClient(), "tnwiki") == []  # type: ignore[arg-type]
    c = FakeClient(json_=STATUS)
    lf = dumps.run_status(c, "tnwiki", "20261201")  # type: ignore[arg-type]
    assert lf is not None and lf.sha1 == "c3"
    assert dumps.run_status(FakeClient(), "tnwiki", "20261201") is None  # type: ignore[arg-type]


def test_sitematrix_and_search() -> None:
    data = {
        "sitematrix": {
            "count": 3,
            "0": {
                "code": "en",
                "site": [
                    {"url": "https://en.wikipedia.org", "dbname": "enwiki", "code": "wiki"},
                    {
                        "url": "https://en.wiktionary.org",
                        "dbname": "enwiktionary",
                        "code": "wiktionary",
                    },
                ],
            },
            "1": {
                "code": "aa",
                "site": [
                    {
                        "url": "https://aa.wikipedia.org",
                        "dbname": "aawiki",
                        "code": "wiki",
                        "closed": True,
                    }
                ],
            },
            "specials": [],
        }
    }
    eds = wikis.editions(FakeClient(action=data))  # type: ignore[arg-type]
    assert [(e.dbname, e.host, e.closed) for e in eds] == [
        ("aawiki", "aa.wikipedia.org", True),
        ("enwiki", "en.wikipedia.org", False),
    ]
    c = FakeClient(action={"query": {"searchinfo": {"totalhits": 42}}, "warnings": {"x": 1}})
    res = wikis.search_count(c, "en.wikipedia.org", "enwiki", 'insource:"a=b"')  # type: ignore[arg-type]
    assert res.totalhits == 42 and "x" in res.warning
    params = c.calls[0][1]
    assert params["srnamespace"] == "0" and params["srinfo"] == "totalhits"


def test_html_to_text() -> None:
    page = "<html><head><title>t</title></head><body><p>A <a href='/x'>link</a></p>"
    page += "<script>no()</script><p>B &amp; C</p></body></html>"
    text = fetch.html_to_text(page)
    assert "A [link](/x)" in text and "B & C" in text and "no()" not in text


def test_fetch_main_wiki(tmp_path: Path, monkeypatch) -> None:
    rev = {"revid": 5, "timestamp": "2026-01-01T00:00:00Z", "slots": {"main": {"content": "Doc."}}}
    answer = {"query": {"pages": [{"pageid": 1, "title": "Doc", "revisions": [rev]}]}}
    monkeypatch.setattr(fetch, "default_client", lambda: FakeClient(action=answer))
    out = tmp_path / "doc.txt"
    assert fetch.main(["--wiki", "www.mediawiki.org", "--title", "Doc", "--out", str(out)]) == 0
    assert "revid: 5" in out.read_text() and "Doc." in out.read_text()
    missing = {"query": {"pages": [{"title": "Doc", "missing": True}]}}
    monkeypatch.setattr(fetch, "default_client", lambda: FakeClient(action=missing))
    fetch.main(["--wiki", "w", "--title", "Doc", "--oldid", "3", "--out", str(out)])
    assert out.read_text().startswith("missing")


def test_fetch_main_url(tmp_path: Path, monkeypatch) -> None:
    c = FakeClient(page=b"<p>Hello</p>")
    monkeypatch.setattr(fetch, "default_client", lambda: c)
    out = tmp_path / "p.txt"
    fetch.main(["https://example.org/", "--out", str(out)])
    assert "Hello" in out.read_text() and "status: 200" in out.read_text()


def test_status_json_roundtrip() -> None:
    assert json.loads(json.dumps(STATUS))["jobs"]["externallinkstable"]["status"] == "done"
