"""The polite client: User-Agent, logging, backoff, maxlag, budget and downloads (no network)."""

import csv
import gzip
import io
import json
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from chattagcite import http


class FakeResp(io.BytesIO):
    def __init__(self, status: int, body: bytes = b"", headers: dict | None = None) -> None:
        super().__init__(body)
        self.status = status
        self.headers = Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v


class Opener:
    """Answers from a queue and records each request."""

    def __init__(self, answers: list) -> None:
        self.answers = list(answers)
        self.requests: list = []

    def __call__(self, req, timeout):
        self.requests.append(req)
        ans = self.answers.pop(0)
        if isinstance(ans, BaseException):
            raise ans
        return ans


def client(tmp_path: Path, answers: list, **kw) -> tuple[http.Client, Opener]:
    op = Opener(answers)
    c = http.Client(
        tmp_path / "usage_log.csv",
        opener=op,
        sleep=lambda s: None,
        monotonic=lambda: 0.0,
        clock=lambda: "2026-12-04T00:00:00.000Z",
        since="",
        **kw,
    )
    return c, op


def rows(tmp_path: Path) -> list[dict]:
    with (tmp_path / "usage_log.csv").open() as fh:
        return list(csv.DictReader(fh))


def test_user_agent_has_contact_url_and_no_email() -> None:
    ua = http.user_agent()
    assert ua.startswith("chattagcite/") and "(https://github.com/obadaKraishan)" in ua
    assert "@" not in ua and "python-urllib/" in ua


def test_kind_of() -> None:
    assert http.kind_of("en.wikipedia.org", "/w/api.php") == "action"
    assert http.kind_of("wikimedia.org", "/api/rest_v1/metrics/pageviews/x") == "analytics"
    assert http.kind_of("dumps.wikimedia.org", "/index.json") == "dumps"
    assert http.kind_of("stream.wikimedia.org", "/v2/stream/x") == "stream"
    assert http.kind_of("example.org", "/") == "web"


def test_action_logs_and_sends_maxlag(tmp_path: Path) -> None:
    body = gzip.compress(json.dumps({"query": {"ok": 1}}).encode())
    c, op = client(tmp_path, [FakeResp(200, body, {"Content-Encoding": "gzip"})])
    data = c.action("en.wikipedia.org", {"list": "search"})
    assert data == {"query": {"ok": 1}}
    url = op.requests[0].full_url
    assert "maxlag=5" in url and "formatversion=2" in url
    assert op.requests[0].get_header("User-agent") == http.user_agent()
    (row,) = rows(tmp_path)
    assert row["host"] == "en.wikipedia.org" and row["status"] == "200"
    assert row["kind"] == "action" and int(row["bytes"]) == len(body)
    assert row["path"].startswith("/w/api.php?")


def test_backoff_then_success(tmp_path: Path) -> None:
    err = urllib.error.HTTPError("u", 429, "slow", {"Retry-After": "3"}, io.BytesIO(b""))  # type: ignore[arg-type]
    c, _ = client(tmp_path, [err, FakeResp(503), FakeResp(200, b"{}")])
    assert c.get_json("https://en.wikipedia.org/w/rest.php/x") == {}
    assert [r["status"] for r in rows(tmp_path)] == ["429", "503", "200"]


def test_maxlag_then_success(tmp_path: Path) -> None:
    lag = json.dumps({"error": {"code": "maxlag", "lag": 7}}).encode()
    c, _ = client(tmp_path, [FakeResp(200, lag, {"Retry-After": "5"}), FakeResp(200, b"{}")])
    assert c.action("en.wikipedia.org", {}) == {}
    assert len(rows(tmp_path)) == 2


def test_maxlag_gives_up(tmp_path: Path) -> None:
    lag = json.dumps({"error": {"code": "maxlag"}}).encode()
    c, _ = client(tmp_path, [FakeResp(200, lag) for _ in range(2)], max_retries=1)
    with pytest.raises(http.SourceBlocked):
        c.action("en.wikipedia.org", {})


def test_403_stops(tmp_path: Path) -> None:
    c, _ = client(tmp_path, [FakeResp(403)])
    with pytest.raises(http.SourceBlocked):
        c.fetch("https://example.org/")


def test_5xx_gives_up(tmp_path: Path) -> None:
    c, _ = client(tmp_path, [FakeResp(500), FakeResp(500)], max_retries=1)
    with pytest.raises(http.SourceBlocked):
        c.fetch("https://example.org/")


def test_network_error_retries_then_stops(tmp_path: Path) -> None:
    err = urllib.error.URLError("down")
    c, _ = client(tmp_path, [err, err], max_retries=1)
    with pytest.raises(http.SourceBlocked):
        c.fetch("https://example.org/")
    assert [r["status"] for r in rows(tmp_path)] == ["0", "0"]


def test_404_and_api_error(tmp_path: Path) -> None:
    err = json.dumps({"error": {"code": "badvalue"}}).encode()
    c, _ = client(tmp_path, [FakeResp(404), FakeResp(200, err), FakeResp(404), FakeResp(500)])
    assert c.get_json("https://example.org/x") is None
    with pytest.raises(RuntimeError, match="badvalue"):
        c.action("en.wikipedia.org", {})
    with pytest.raises(RuntimeError, match="404"):
        c.action("en.wikipedia.org", {})


def test_call_budget(tmp_path: Path) -> None:
    c, _ = client(
        tmp_path, [FakeResp(200, b"{}") for _ in range(3)], limits=http.Limits(max_calls=2)
    )
    c.fetch("https://example.org/1")
    c.fetch("https://example.org/2")
    with pytest.raises(http.BudgetExceeded):
        c.fetch("https://example.org/3")


def test_byte_budget(tmp_path: Path) -> None:
    c, _ = client(
        tmp_path, [FakeResp(200, b"x" * 10) for _ in range(2)], limits=http.Limits(max_bytes=10)
    )
    c.fetch("https://example.org/1")
    with pytest.raises(http.BudgetExceeded):
        c.fetch("https://example.org/2")


def test_head_size(tmp_path: Path) -> None:
    c, op = client(tmp_path, [FakeResp(200, b"", {"Content-Length": "123"}), FakeResp(404)])
    assert c.head_size("https://dumps.wikimedia.org/a.gz") == 123
    assert op.requests[0].get_method() == "HEAD"
    assert c.head_size("https://dumps.wikimedia.org/b.gz") is None


def test_analytics_pacing(tmp_path: Path) -> None:
    slept: list[float] = []
    op = Opener([FakeResp(200, b"{}") for _ in range(2)])
    c = http.Client(
        tmp_path / "log.csv", opener=op, sleep=slept.append, monotonic=lambda: 100.0, since=""
    )
    url = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/x"
    c.get_json(url)
    c.get_json(url)
    assert slept[0] == pytest.approx(http.ANALYTICS_INTERVAL)


def test_download_once_and_read_only(tmp_path: Path) -> None:
    c, _ = client(tmp_path, [FakeResp(200, b"abc" * 1000)])
    dest = tmp_path / "raw" / "f.gz"
    assert c.download("https://dumps.wikimedia.org/f.gz", dest, expected_size=3000) == 3000
    assert dest.read_bytes() == b"abc" * 1000
    assert not (dest.stat().st_mode & 0o222)
    with pytest.raises(FileExistsError):
        c.download("https://dumps.wikimedia.org/f.gz", dest)
    (row,) = rows(tmp_path)
    assert row["bytes"] == "3000" and row["kind"] == "dumps"


def test_download_refuses_large_file(tmp_path: Path) -> None:
    c, op = client(tmp_path, [], limits=http.Limits(max_file_bytes=100))
    with pytest.raises(http.BudgetExceeded):
        c.download("https://dumps.wikimedia.org/big.gz", tmp_path / "big.gz", expected_size=101)
    assert op.requests == []


def test_stream_stops_past_file_limit(tmp_path: Path) -> None:
    c, _ = client(tmp_path, [FakeResp(200, b"x" * 300)], limits=http.Limits(max_file_bytes=100))
    dest = tmp_path / "f.gz"
    with pytest.raises(http.BudgetExceeded):
        c.download("https://dumps.wikimedia.org/f.gz", dest)
    assert not dest.exists() and not dest.with_name("f.gz.part").exists()
    (row,) = rows(tmp_path)
    assert int(row["bytes"]) > 100


def test_stream_http_errors(tmp_path: Path) -> None:
    e404 = urllib.error.HTTPError("u", 404, "no", Message(), io.BytesIO(b""))
    e403 = urllib.error.HTTPError("u", 403, "no", Message(), io.BytesIO(b""))
    c, _ = client(tmp_path, [e404, e403])
    with pytest.raises(RuntimeError, match="404"), c.stream("https://dumps.wikimedia.org/x"):
        pass
    with pytest.raises(http.SourceBlocked), c.stream("https://dumps.wikimedia.org/x"):
        pass


def test_default_client(tmp_path: Path) -> None:
    c = http.default_client(tmp_path)
    assert c.log.path == tmp_path / "data" / "usage_log.csv"
    assert c.used() == (0, 0)


def test_pacing_across_requests(tmp_path: Path) -> None:
    """Two requests start at least MIN_INTERVAL apart; a slow API call buys a 5 s wait."""
    now = [1000.0]
    slept: list[float] = []

    def sleep(sec: float) -> None:
        slept.append(round(sec, 3))
        now[0] += sec

    class SlowOpener(Opener):
        def __call__(self, req, timeout):
            if "slow" in req.full_url:
                now[0] += 2.0
            return super().__call__(req, timeout)

    op = SlowOpener([FakeResp(200, b"{}") for _ in range(3)])
    c = http.Client(tmp_path / "log.csv", opener=op, sleep=sleep, wall=lambda: now[0], since="")
    c.fetch("https://en.wikipedia.org/w/api.php?a=1")
    c.fetch("https://en.wikipedia.org/w/api.php?slow=1")
    c.fetch("https://en.wikipedia.org/w/api.php?a=3")
    assert slept == [http.MIN_INTERVAL, http.SLOW_WAIT]
    lock = tmp_path / ".request.lock"
    assert float(lock.read_text()) == now[0] + http.MIN_INTERVAL
    lock.write_text("not a number")
    assert http.RequestLock.next_allowed(lock.open()) == 0.0


def test_lock_file_from_env_and_default(tmp_path: Path) -> None:
    env = {"WIKIMEDIA_LOCK_FILE": str(tmp_path / "x.lock")}
    assert http.default_lock_file(env) == tmp_path / "x.lock"
    mac = http.default_lock_file({}, platform="darwin")
    assert mac == Path.home() / "Library" / "Caches" / "wikimedia-clients" / "request.lock"
    xdg = http.default_lock_file({"XDG_CACHE_HOME": str(tmp_path)}, platform="linux")
    assert xdg == tmp_path / "wikimedia-clients" / "request.lock"
    plain = http.default_lock_file({}, platform="linux")
    assert plain == Path.home() / ".cache" / "wikimedia-clients" / "request.lock"


def test_client_uses_the_env_lock(tmp_path: Path, private_lock: Path) -> None:
    c, _ = client(tmp_path, [FakeResp(200, b"{}")])
    assert c.lock.path == private_lock
    c.fetch("https://en.wikipedia.org/w/api.php?a=1")
    assert private_lock.exists()


def test_dump_slots_two_then_wait(tmp_path: Path) -> None:
    waits: list[float] = []
    slots = http.DumpSlots(tmp_path, n=2, sleep=waits.append)
    a = slots.try_take()
    b = slots.try_take()
    assert a is not None and b is not None and {a[0], b[0]} == {0, 1}
    assert slots.try_take() is None  # a third download waits
    a[1].close()  # closing the file releases its flock
    c = slots.try_take()
    assert c is not None and c[0] == a[0]
    b[1].close()
    c[1].close()
    with slots.held() as i:
        assert i == 0
    assert waits == []


def test_stream_releases_the_request_lock(tmp_path: Path, private_lock: Path) -> None:
    """While a dump streams, another request can take the lock (non-blocking flock)."""
    import fcntl

    c, _ = client(tmp_path, [FakeResp(200, b"abc" * 10)])
    with c.stream("https://dumps.wikimedia.org/x.gz") as src:
        with private_lock.open("a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)  # would raise if still held
            fcntl.flock(fh, fcntl.LOCK_UN)
        slot = c.slots.try_take()  # one of the two slots is in use, the other is free
        assert slot is not None and slot[0] == 1
        assert c.slots.try_take() is None
        slot[1].close()
        assert src.read() == b"abc" * 10


def test_min_interval_and_floor(tmp_path: Path) -> None:
    now = [1000.0]
    slept: list[float] = []

    def sleep(sec: float) -> None:
        slept.append(round(sec, 3))
        now[0] += sec

    op = Opener([FakeResp(200, b"{}") for _ in range(3)])
    c = http.Client(
        tmp_path / "log.csv",
        opener=op,
        sleep=sleep,
        wall=lambda: now[0],
        since="",
        min_interval=1.0,
    )
    c.fetch("https://en.wikipedia.org/w/api.php?a=1")
    c.fetch("https://en.wikipedia.org/w/api.php?a=2")
    assert slept == [1.0]
    # Another kind of request waits only for the shared gap, not for the client's own pace.
    c.fetch("https://dumps.wikimedia.org/x/dumpstatus.json")
    assert slept == [1.0, http.MIN_INTERVAL]
    low = http.Client(tmp_path / "log.csv", min_interval=0.01)
    assert low.min_interval == http.MIN_INTERVAL


def test_api_error_has_code(tmp_path: Path) -> None:
    err = json.dumps({"error": {"code": "nosuchrevid"}}).encode()
    c, _ = client(tmp_path, [FakeResp(200, err)])
    with pytest.raises(http.ApiError) as exc:
        c.action("en.wikipedia.org", {"action": "compare"})
    assert exc.value.code == "nosuchrevid" and exc.value.host == "en.wikipedia.org"


def test_quiet_window() -> None:
    from datetime import datetime, timezone

    # Monday 7 Dec 2026, 11:00 Central = 17:00 UTC
    inside = datetime(2026, 12, 7, 17, 0, tzinfo=timezone.utc)
    end = http.quiet_until(inside)
    assert end is not None and end.astimezone(timezone.utc).hour == 19
    assert http.quiet_until(datetime(2026, 12, 7, 19, 0, tzinfo=timezone.utc)) is None
    assert http.quiet_until(datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc)) is None


def test_client_sleeps_through_quiet_window(tmp_path: Path) -> None:
    from datetime import datetime, timezone

    now = [datetime(2026, 12, 7, 18, 0, tzinfo=timezone.utc).timestamp()]
    slept: list[float] = []

    def sleep(sec: float) -> None:
        slept.append(sec)
        now[0] += sec

    op = Opener([FakeResp(200, b"{}"), FakeResp(200, b"{}")])
    c = http.Client(
        tmp_path / "log.csv",
        opener=op,
        sleep=sleep,
        wall=lambda: now[0],
        since="",
        respect_quiet=True,
    )
    c.fetch("https://dumps.wikimedia.org/index.json")  # not an API call: no wait
    assert slept == []
    c.fetch("https://en.wikipedia.org/w/api.php?a=1")
    assert slept[0] == pytest.approx(3600.0)


def test_budget_by_kind(tmp_path: Path) -> None:
    c, _ = client(
        tmp_path,
        [FakeResp(200, b"{}") for _ in range(3)],
        limits=http.Limits(max_calls=1, kinds=("action",)),
    )
    c.fetch("https://dumps.wikimedia.org/a")  # dumps calls do not count
    c.fetch("https://en.wikipedia.org/w/api.php?a=1")
    with pytest.raises(http.BudgetExceeded):
        c.fetch("https://en.wikipedia.org/w/api.php?a=2")


def test_usage_totals_read_only_new_lines(tmp_path) -> None:
    log = http.UsageLog(tmp_path / "log.csv")
    log.append("2026-12-05T00:00:00.000Z", "GET", "https://a.org/w/api.php?x=1", 200, 10)
    assert log.totals() == (1, 10)
    log.append("2026-12-05T00:00:01.000Z", "GET", "https://dumps.wikimedia.org/f", 200, 5)
    assert log.totals() == (2, 15)
    assert log.totals(kinds=("action",)) == (1, 10)
    assert log.totals(since="2026-12-05T00:00:01") == (1, 5)
    other = http.UsageLog(tmp_path / "log.csv")  # another process appends
    other.append("2026-12-05T00:00:02.000Z", "GET", "https://a.org/w/api.php?y", 429, 0)
    assert log.totals() == (3, 15)
    (tmp_path / "log.csv").write_text("time,method,host,path,status,bytes,kind\n")
    assert log.totals() == (0, 0)  # a file that shrank is read again


def test_stream_sends_extra_headers_but_keeps_its_user_agent(tmp_path: Path) -> None:
    c, op = client(tmp_path, [FakeResp(200, b"data")])
    hdr = {"Last-Event-ID": '[{"topic":"t","partition":0,"timestamp":1}]', "User-Agent": "x"}
    with c.stream("https://stream.wikimedia.org/v2/stream/x", headers=hdr) as src:
        assert src.read() == b"data"
    (req,) = op.requests
    assert req.get_header("Last-event-id") == hdr["Last-Event-ID"]
    assert req.get_header("User-agent") == http.user_agent()
    (row,) = rows(tmp_path)
    assert row["kind"] == "stream" and row["bytes"] == "4"
