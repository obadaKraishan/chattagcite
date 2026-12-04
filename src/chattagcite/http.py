"""Polite HTTP access to Wikimedia services and other public pages.

Every request:

- carries the project's User-Agent, whose contact is a URL, never an email address;
- waits for the previous one to finish: a file lock makes requests sequential across every
  process of this project on the machine, not only within one;
- sends ``maxlag`` to the MediaWiki Action API and waits when the servers are lagged;
- backs off on HTTP 429 and 5xx, honouring ``Retry-After``; an HTTP 403 stops the source;
- keeps any two requests at least ``MIN_INTERVAL`` seconds apart, across processes, waits
  ``SLOW_WAIT`` seconds after a slow Action API call, and keeps Analytics (page views) calls at
  least ``ANALYTICS_INTERVAL`` seconds apart;
- counts against the session budget (calls, bytes, and the size of one file), read back from
  the usage log so that separate processes share it;
- adds one line to the usage log: time, method, host, path, status, bytes and kind.

The log never holds a response body, and the client never asks for user names or ids.
"""

from __future__ import annotations

import contextlib
import csv
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any
from urllib.parse import urlencode, urlsplit

from chattagcite import __version__

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows has no flock; the lock is then a no-op
    fcntl = None  # type: ignore[assignment]

CONTACT_URL = "https://github.com/obadaKraishan"
LOG_FIELDS = ["time", "method", "host", "path", "status", "bytes", "kind"]
MAXLAG_SECONDS = 5
#: At most 60 Analytics calls a minute, the limit while another project also calls Wikimedia.
ANALYTICS_INTERVAL = 1.05
#: The least time between the starts of any two requests, across every process of the project:
#: about 171 a minute, under Wikimedia's 200 a minute for a client known by its User-Agent and
#: under the Robot policy's 5 a second.
MIN_INTERVAL = 0.35
#: After an Action API request that took longer than SLOW_SECONDS, wait SLOW_WAIT seconds
#: before the next request (the Robot policy's rule for expensive calls).
SLOW_SECONDS = 1.0
SLOW_WAIT = 5.0


class SourceBlocked(RuntimeError):
    """The source answered 403, or kept failing after every retry. Stop using it."""


class BudgetExceeded(RuntimeError):
    """The next request, or the next bytes, would go over the session budget."""


def user_agent() -> str:
    """The User-Agent sent with every request."""
    py = f"{sys.version_info.major}.{sys.version_info.minor}"
    return f"chattagcite/{__version__} ({CONTACT_URL}) python-urllib/{py}"


def kind_of(host: str, path: str) -> str:
    """Group a request: action, analytics, dumps, stream or web."""
    if path.endswith("/w/api.php"):
        return "action"
    if host == "wikimedia.org" and path.startswith("/api/rest_v1/metrics/"):
        return "analytics"
    if host == "dumps.wikimedia.org":
        return "dumps"
    if host == "stream.wikimedia.org":
        return "stream"
    return "web"


def now_utc() -> str:
    """UTC time with milliseconds."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


@dataclass(frozen=True)
class Limits:
    """The session budget: calls in all, bytes in all, and the largest single file."""

    max_calls: int = 2000
    max_bytes: int = 500_000_000
    max_file_bytes: int = 300_000_000


class UsageLog:
    """Append-only CSV of request metadata."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def append(self, when: str, method: str, url: str, status: int, nbytes: int) -> None:
        parts = urlsplit(url)
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        new = not self.path.exists() or self.path.stat().st_size == 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            if new:
                writer.writerow(LOG_FIELDS)
            kind = kind_of(parts.netloc, parts.path)
            writer.writerow([when, method, parts.netloc, path, status, nbytes, kind])

    def totals(self, since: str = "") -> tuple[int, int]:
        """Calls and bytes logged at or after ``since`` (an ISO time in UTC)."""
        if not self.path.exists():
            return 0, 0
        calls = nbytes = 0
        with self.path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row["time"] >= since:
                    calls += 1
                    nbytes += int(row["bytes"] or 0)
        return calls, nbytes


class RequestLock:
    """An advisory ``flock`` held for the length of one request.

    The lock file also holds the wall-clock time before which the next request may not start,
    so the pacing holds across processes.
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    @contextlib.contextmanager
    def held(self) -> Iterator[IO[str]]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a+") as fh:
            if fcntl is not None:
                fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield fh
            finally:
                if fcntl is not None:
                    fcntl.flock(fh, fcntl.LOCK_UN)

    @staticmethod
    def next_allowed(fh: IO[str]) -> float:
        fh.seek(0)
        try:
            return float(fh.read().strip() or 0)
        except ValueError:
            return 0.0

    @staticmethod
    def set_next_allowed(fh: IO[str], when: float) -> None:
        fh.seek(0)
        fh.truncate()
        fh.write(f"{when:.3f}")
        fh.flush()


class _Counting:
    """Wrap a response and count the bytes read from the wire."""

    def __init__(self, raw: IO[bytes], on_bytes: Callable[[int], None]) -> None:
        self.raw = raw
        self.on_bytes = on_bytes
        self.total = 0

    def read(self, size: int = -1) -> bytes:
        data = self.raw.read(size)
        self.total += len(data)
        self.on_bytes(self.total)
        return data

    def readable(self) -> bool:
        return True


def _default_opener(req: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.urlopen(req, timeout=timeout)


class Client:
    """A sequential, logged, budgeted HTTP client. Pass a fake ``opener`` in tests."""

    def __init__(
        self,
        log_path: Path | str,
        lock_path: Path | str | None = None,
        limits: Limits | None = None,
        since: str | None = None,
        opener: Callable[[urllib.request.Request, float], Any] = _default_opener,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        clock: Callable[[], str] = now_utc,
        wall: Callable[[], float] = time.time,
        max_retries: int = 5,
        base_delay: float = 2.0,
        timeout: float = 60.0,
    ) -> None:
        self.log = UsageLog(log_path)
        lock = lock_path if lock_path is not None else Path(log_path).with_name(".request.lock")
        self.lock = RequestLock(lock)
        self.limits = limits or Limits()
        self.since = since if since is not None else os.environ.get("CHATTAGCITE_SINCE", "")
        self.opener = opener
        self.sleep = sleep
        self.monotonic = monotonic
        self.clock = clock
        self.wall = wall
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.timeout = timeout
        self._last_analytics: float | None = None

    # -- budget ---------------------------------------------------------------------------

    def used(self) -> tuple[int, int]:
        return self.log.totals(self.since)

    def _check_call(self) -> None:
        calls, nbytes = self.used()
        if calls >= self.limits.max_calls:
            raise BudgetExceeded(f"The session's {self.limits.max_calls:,} calls are used up.")
        if nbytes >= self.limits.max_bytes:
            raise BudgetExceeded(f"The session's {self.limits.max_bytes:,} bytes are used up.")

    def _check_size(self, size: int | None) -> None:
        if size is None:
            return
        if size > self.limits.max_file_bytes:
            raise BudgetExceeded(
                f"The file is {size:,} bytes, over the {self.limits.max_file_bytes:,}-byte "
                "limit for one file. It waits for the maintainer's yes."
            )
        _, nbytes = self.used()
        if nbytes + size > self.limits.max_bytes:
            raise BudgetExceeded(
                f"{size:,} more bytes would go over the session's {self.limits.max_bytes:,}."
            )

    # -- requests -------------------------------------------------------------------------

    def _request(self, url: str, method: str, encoding: str) -> urllib.request.Request:
        headers = {"User-Agent": user_agent(), "Accept-Encoding": encoding}
        return urllib.request.Request(url, method=method, headers=headers)

    def _pace(self, kind: str) -> None:
        if kind != "analytics":
            return
        now = self.monotonic()
        if self._last_analytics is not None:
            wait = self._last_analytics + ANALYTICS_INTERVAL - now
            if wait > 0:
                self.sleep(wait)
                now = max(now + wait, self.monotonic())
        self._last_analytics = now

    def _wait_turn(self, fh: IO[str]) -> float:
        """Sleep until the shared pacing allows a request; return the start time."""
        wait = RequestLock.next_allowed(fh) - self.wall()
        if wait > 0:
            self.sleep(wait)
        return self.wall()

    def _done(self, fh: IO[str], start: float, kind: str) -> None:
        """Set when the next request may start."""
        end = self.wall()
        nxt = start + MIN_INTERVAL
        if kind == "action" and end - start > SLOW_SECONDS:
            nxt = end + SLOW_WAIT
        RequestLock.set_next_allowed(fh, max(nxt, end))

    def _delay(self, headers: Any, attempt: int) -> float:
        retry_after = headers.get("Retry-After") if headers is not None else None
        if retry_after:
            with contextlib.suppress(ValueError):
                return max(float(retry_after), 1.0)
        return self.base_delay * (2**attempt)

    def fetch(self, url: str, method: str = "GET") -> tuple[int, bytes, Any]:
        """Send one request (with retries) and return (status, body, headers).

        The body is decompressed when the server gzipped it. A 404 is returned, not raised.
        """
        parts = urlsplit(url)
        kind = kind_of(parts.netloc, parts.path)
        for attempt in range(self.max_retries + 1):
            self._check_call()
            self._pace(kind)
            with self.lock.held() as fh:
                start = self._wait_turn(fh)
                when = self.clock()
                try:
                    resp = self.opener(self._request(url, method, "gzip"), self.timeout)
                    status = resp.status
                except urllib.error.HTTPError as exc:
                    resp, status = exc, exc.code
                except (urllib.error.URLError, TimeoutError, ConnectionError):
                    self.log.append(when, method, url, 0, 0)
                    self._done(fh, start, kind)
                    if attempt < self.max_retries:
                        self.sleep(self.base_delay * (2**attempt))
                        continue
                    raise SourceBlocked(f"{parts.netloc} kept failing (network).") from None
                raw = resp.read() if method != "HEAD" else b""
                headers = resp.headers
                self.log.append(when, method, url, status, len(raw))
                self._done(fh, start, kind)
            if status == 403:
                raise SourceBlocked(f"{parts.netloc} answered 403. Stop using this source.")
            if status == 429 or status >= 500:
                if attempt < self.max_retries:
                    self.sleep(self._delay(headers, attempt))
                    continue
                raise SourceBlocked(f"{parts.netloc} kept answering HTTP {status}.")
            body = raw
            if raw[:2] == b"\x1f\x8b" and (headers.get("Content-Encoding") or "") == "gzip":
                body = gzip.decompress(raw)
            if kind == "action" and _maxlag(body):
                if attempt < self.max_retries:
                    self.sleep(self._delay(headers, attempt))
                    continue
                raise SourceBlocked(f"{parts.netloc} stayed lagged past maxlag.")
            return status, body, headers
        raise SourceBlocked(f"{parts.netloc} gave up.")  # pragma: no cover

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        """GET a JSON document; None on 404."""
        full = f"{url}?{urlencode(params)}" if params else url
        status, body, _ = self.fetch(full)
        if status == 404:
            return None
        if status != 200:
            raise RuntimeError(f"{urlsplit(url).netloc} answered HTTP {status}.")
        return json.loads(body)

    def action(self, host: str, params: dict[str, Any]) -> dict[str, Any]:
        """Call a MediaWiki Action API with JSON, formatversion 2 and maxlag."""
        full = {"action": "query", "format": "json", "formatversion": "2"}
        full.update(params)
        full["maxlag"] = MAXLAG_SECONDS
        data = self.get_json(f"https://{host}/w/api.php", full)
        if data is None:
            raise RuntimeError(f"{host} answered 404.")
        if "error" in data:
            raise RuntimeError(f"{host} answered with an error: {data['error'].get('code')}")
        return data

    def head_size(self, url: str) -> int | None:
        """The size of a file from a HEAD request, or None when not found or not said."""
        status, _, headers = self.fetch(url, method="HEAD")
        if status != 200:
            return None
        length = headers.get("Content-Length")
        return int(length) if length is not None else None

    @contextlib.contextmanager
    def stream(self, url: str, expected_size: int | None = None) -> Iterator[IO[bytes]]:
        """Open ``url`` for streaming, as a file-like object counting its bytes.

        The bytes count against the session budget while they arrive; the request is logged
        when the stream closes. The lock is held for the whole stream: one download at a time.
        """
        self._check_call()
        self._check_size(expected_size)
        start_calls, start_bytes = self.used()
        del start_calls
        limit_total = self.limits.max_bytes - start_bytes
        limit_file = self.limits.max_file_bytes

        def guard(total: int) -> None:
            if total > limit_file:
                raise BudgetExceeded("The stream passed the limit for one file.")
            if total > limit_total:
                raise BudgetExceeded("The stream passed the session's byte budget.")

        kind = kind_of(urlsplit(url).netloc, urlsplit(url).path)
        with self.lock.held() as fh:
            start = self._wait_turn(fh)
            when = self.clock()
            try:
                resp = self.opener(self._request(url, "GET", "identity"), self.timeout)
                status = resp.status
            except urllib.error.HTTPError as exc:
                self.log.append(when, "GET", url, exc.code, 0)
                self._done(fh, start, kind)
                if exc.code == 403:
                    raise SourceBlocked(f"{urlsplit(url).netloc} answered 403.") from None
                raise RuntimeError(f"{url} answered HTTP {exc.code}.") from None
            counting = _Counting(resp, guard)
            try:
                yield counting  # type: ignore[misc]
            finally:
                self.log.append(when, "GET", url, status, counting.total)
                self._done(fh, start, kind)
                with contextlib.suppress(Exception):
                    resp.close()

    def download(self, url: str, dest: Path | str, expected_size: int | None = None) -> int:
        """Stream ``url`` to ``dest`` once; raw files are written once and never replaced."""
        dest = Path(dest)
        if dest.exists():
            raise FileExistsError(f"{dest} exists. Raw files are written once.")
        tmp = dest.with_name(dest.name + ".part")
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.stream(url, expected_size) as src, tmp.open("xb") as out:
                while chunk := src.read(1 << 20):
                    out.write(chunk)
                total = src.total
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        tmp.rename(dest)
        dest.chmod(0o444)
        return total


def _maxlag(body: bytes) -> bool:
    if b'"maxlag"' not in body[:2000]:
        return False
    try:
        data = json.loads(body)
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("error", {}).get("code") == "maxlag"


def default_client(root: Path | str | None = None, **kwargs: Any) -> Client:
    """A client logging to ``<root>/data/usage_log.csv`` (root: the repository)."""
    base = Path(root) if root is not None else Path.cwd()
    return Client(base / "data" / "usage_log.csv", **kwargs)
