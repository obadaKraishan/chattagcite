"""The backfill: plan, stream one file, the manifest as progress, ingest (no network)."""

import csv
import gzip
import hashlib
import io
import json
from email.message import Message
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from chattagcite import backfill, http

HEADER = b"""CREATE TABLE `externallinks` (
  `el_id` int(10) unsigned NOT NULL AUTO_INCREMENT,
  `el_from` int(10) unsigned NOT NULL DEFAULT 0,
  `el_to_domain_index` varbinary(255) NOT NULL DEFAULT '',
  `el_to_path` blob DEFAULT NULL,
  PRIMARY KEY (`el_id`)
) ENGINE=InnoDB;
INSERT INTO `externallinks` VALUES
(1,10,'https://com.example.www.','/a?utm_source=chatgpt.com'),
(2,10,'https://org.example.','/b?x=1'),
(3,11,'https://com.example.','/c?utm_source=perplexity');
-- Dump completed on 2026-03-01 15:04:48
"""
FILE = gzip.compress(HEADER)


class Resp(io.BytesIO):
    def __init__(self, status: int, body: bytes = b"") -> None:
        super().__init__(body)
        self.status = status
        self.headers = Message()


def status_json(wiki: str, run: str, sha1: str, size: int, state: str = "done") -> bytes:
    name = f"{wiki}-{run}-externallinks.sql.gz"
    files = {name: {"size": size, "url": f"/{wiki}/{run}/{name}", "sha1": sha1}}
    job = {"status": state, "updated": "2026-03-02 10:00:00", "files": files}
    return json.dumps({"jobs": {"externallinkstable": job}}).encode()


def make_client(tmp_path: Path, routes: dict) -> tuple[http.Client, list[str]]:
    seen: list[str] = []

    def opener(req, timeout):
        seen.append(req.full_url)
        for key, answer in routes.items():
            if key in req.full_url:
                ans = answer() if callable(answer) else answer
                return Resp(*ans)
        import urllib.error

        raise urllib.error.HTTPError(req.full_url, 404, "no", Message(), io.BytesIO(b""))

    c = http.Client(
        tmp_path / "log.csv",
        opener=opener,
        sleep=lambda s: None,
        since="",
        limits=http.Limits(max_calls=100, max_bytes=10**9, max_file_bytes=10**9),
    )
    return c, seen


def job(tmp_path: Path, wiki: str = "fywiki", run: str = "20260301") -> backfill.Job:
    return backfill.Job(
        wiki, run, str(tmp_path / "out"), str(tmp_path / "log.csv"), "", 10**9, 0.35
    )


def test_stream_one_writes_rows_and_manifest(tmp_path: Path) -> None:
    sha = hashlib.sha1(FILE).hexdigest()
    c, _ = make_client(
        tmp_path,
        {
            "dumpstatus.json": (200, status_json("fywiki", "20260301", sha, len(FILE))),
            "externallinks.sql.gz": lambda: (200, FILE),
        },
    )
    entry = backfill.stream_one(job(tmp_path), client=c)
    assert entry["status"] == "ok" and entry["sha1_ok"] and entry["rows_total"] == 3
    assert entry["rows_tagged"] == 2 and entry["dump_completed"] == "2026-03-01 15:04:48"
    dest = tmp_path / "out" / "20260301" / "fywiki.parquet"
    table = pq.read_table(dest).to_pylist()
    assert [r["tags"] for r in table] == ["chatgpt", "perplexity"]
    assert table[0]["host"] == "www.example.com" and table[0]["page_id"] == 10
    assert set(table[0]) == set(backfill.RAW_COLUMNS)
    assert not dest.stat().st_mode & 0o222
    assert backfill.done_wikis(tmp_path / "out", "20260301") == {"fywiki"}
    assert backfill.streamed_bytes(tmp_path / "out") == len(FILE)
    with pytest.raises(FileExistsError):
        backfill.write_parquet_once([], dest)


def test_stream_one_bad_sha1_tries_twice_and_writes_nothing(tmp_path: Path) -> None:
    c, seen = make_client(
        tmp_path,
        {
            "dumpstatus.json": (200, status_json("fywiki", "20260301", "0" * 40, len(FILE))),
            "externallinks.sql.gz": lambda: (200, FILE),
        },
    )
    entry = backfill.stream_one(job(tmp_path), client=c)
    assert entry["status"] == "check_failed" and entry["attempts"] == 2
    assert sum("externallinks.sql.gz" in u for u in seen) == 2
    assert not (tmp_path / "out" / "20260301" / "fywiki.parquet").exists()
    assert backfill.streamed_bytes(tmp_path / "out") == 2 * len(FILE)
    assert backfill.done_wikis(tmp_path / "out", "20260301") == set()


def test_stream_one_without_file_or_not_done(tmp_path: Path) -> None:
    c, _ = make_client(tmp_path, {})
    assert backfill.stream_one(job(tmp_path), client=c)["status"] == "no_file"
    c, _ = make_client(
        tmp_path,
        {"dumpstatus.json": (200, status_json("kywiki", "20260301", "x", 1, "in-progress"))},
    )
    assert backfill.stream_one(job(tmp_path, "kywiki"), client=c)["status"] == "not_done"
    assert backfill.done_wikis(tmp_path / "out", "20260301") == {"fywiki"}


def test_run_job_records_errors(tmp_path: Path) -> None:
    bad = backfill.Job(
        "fywiki",
        "20260301",
        str(tmp_path / "out"),
        "/nonexistent/x/log.csv",
        "",
        1,
        0.35,
        lock=str(tmp_path / "l.lock"),
    )
    entry = backfill._run_job(bad)
    assert entry["status"] == "error"


def test_plan_and_wikipedias(tmp_path: Path) -> None:
    editions = tmp_path / "editions.csv"
    with editions.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["dbname", "code", "host", "closed"])
        w.writerow(["fywiki", "fy", "fy.wikipedia.org", "False"])
        w.writerow(["kywiki", "ky", "ky.wikipedia.org", "False"])
        w.writerow(["zzwiki", "zz", "zz.wikipedia.org", "True"])
    index = {
        "wikis": {
            "fywiki": json.loads(status_json("fywiki", "20261201", "a", 99)),
            "kywiki": {"jobs": {}},
            "commonswiki": {},
        }
    }
    assert backfill.wikipedias(editions, index) == ["fywiki", "kywiki"]
    listing = b'<a href="20260301/">20260301/</a> <a href="20261201/">x</a> <a href="latest/">'
    c, _ = make_client(tmp_path, {"/fywiki/": (200, listing), "/kywiki/": (200, b"")})
    out = tmp_path / "plan.csv"
    assert backfill.make_plan(c, ["fywiki", "kywiki"], index, out) == 2
    assert backfill.make_plan(c, ["fywiki"], index, out) == 0  # resumable
    plan = backfill.read_plan(out)
    assert [(r["wiki"], r["run"], r["est_bytes"]) for r in plan] == [
        ("fywiki", "20260301", "99"),
        ("fywiki", "20261201", "99"),
    ]
    st = backfill.status(plan, tmp_path / "raw")
    assert st["runs"]["20260301"] == {"planned": 1, "est_bytes": 99, "ok": 0, "bytes": 0}


def test_ingest_write_once(tmp_path: Path) -> None:
    art = tmp_path / "artifact" / "backfill-20260301" / "20260301"
    backfill.write_parquet_once([], art / "fywiki.parquet")
    backfill.append_manifest(art / "manifest.jsonl", {"wiki": "fywiki", "status": "ok", "bytes": 5})
    raw = tmp_path / "raw"
    assert backfill.ingest(tmp_path / "artifact", raw) == {
        "copied": 1,
        "same": 0,
        "manifest_lines": 1,
    }
    assert backfill.ingest(tmp_path / "artifact", raw) == {
        "copied": 0,
        "same": 1,
        "manifest_lines": 0,
    }
    assert (
        backfill.status([{"wiki": "fywiki", "run": "20260301", "est_bytes": "7"}], raw)["runs"][
            "20260301"
        ]["ok"]
        == 1
    )


def test_main_status_and_errors(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    plan = tmp_path / "plan.csv"
    plan.write_text("wiki,run,est_bytes\nfywiki,20260301,10\n")
    assert backfill.main(["status", "--plan", str(plan), "--raw", str(tmp_path / "raw")]) == 0
    assert '"planned": 1' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        backfill.main(["stream", "--run", "1", "--wikis", "all", "--out", "x", "--workers", "3"])
    with pytest.raises(SystemExit):
        backfill.main(["stream", "--run", "1", "--wikis", "all", "--out", "x"])
    assert backfill.where() in ("mac", "actions")


def test_stream_all_skips_done_runs_and_keeps_the_cap(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    out = tmp_path / "raw"
    backfill.append_manifest(
        out / "20260301" / "manifest.jsonl", {"wiki": "fywiki", "status": "ok", "bytes": 60}
    )
    plan = [
        {"wiki": "fywiki", "run": "20260301", "est_bytes": "60"},
        {"wiki": "fywiki", "run": "20260401", "est_bytes": "60"},
    ]
    n = backfill.stream_all(plan, out, tmp_path / "log.csv", 1, 100, 0.35)
    assert n == 1  # the first run was done; the second would pass the cap of 100 bytes
    printed = capsys.readouterr().out
    assert "would pass the byte cap" in printed and "not complete" in printed


def test_stream_one_retries_a_network_error(tmp_path: Path) -> None:
    import urllib.error

    sha = hashlib.sha1(FILE).hexdigest()
    answers = iter([urllib.error.URLError("handshake timed out"), (200, FILE)])

    def gz():
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    c, _ = make_client(
        tmp_path,
        {
            "dumpstatus.json": (200, status_json("fywiki", "20260301", sha, len(FILE))),
            "externallinks.sql.gz": gz,
        },
    )
    c.max_retries = 0
    entry = backfill.stream_one(job(tmp_path), client=c)
    assert entry["status"] == "ok" and entry["attempts"] == 2
