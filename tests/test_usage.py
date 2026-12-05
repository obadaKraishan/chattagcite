import csv

from chattagcite import usage


def test_summary_drops_paths_and_query_strings(tmp_path):
    log = tmp_path / "usage_log.csv"
    with log.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["time", "method", "host", "path", "status", "bytes", "kind"])
        w.writerow(
            [
                "2026-12-05T01:00:00.000Z",
                "GET",
                "xx.org",
                "/w/api.php?pageids=1",
                "200",
                "10",
                "action",
            ]
        )
        w.writerow(
            [
                "2026-12-05T02:00:00.000Z",
                "GET",
                "xx.org",
                "/w/api.php?pageids=2",
                "200",
                "5",
                "action",
            ]
        )
        w.writerow(
            ["2026-12-05T03:00:00.000Z", "GET", "xx.org", "/w/api.php?x", "429", "0", "action"]
        )
        w.writerow(["2026-12-06T00:00:00.000Z", "GET", "dumps.x.org", "/a.gz", "200", "", "dumps"])
    out = tmp_path / "daily.csv"
    assert usage.main(["--log", str(log), "--out", str(out)]) == 0
    rows = list(csv.DictReader(out.open()))
    assert [r["requests"] for r in rows] == ["2", "1", "1"]
    assert rows[0] == {
        "date": "2026-12-05",
        "host": "xx.org",
        "kind": "action",
        "status": "200",
        "requests": "2",
        "bytes": "15",
    }
    text = out.read_text()
    assert "pageids" not in text and "/a.gz" not in text
