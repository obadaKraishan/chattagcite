"""Read the ``externallinks`` table from a MediaWiki SQL dump, and rebuild its URLs.

Since MediaWiki 1.41 a row holds ``el_id``, ``el_from`` (the page id), ``el_to_domain_index``
(the protocol and the host with its labels reversed, ending in a dot, then the port) and
``el_to_path`` (the path, query and fragment). For example ``https://com.example.www.`` and
``/a?b=1`` give ``https://www.example.com/a?b=1``.

The streaming filter reads the gzip file once, line by line, and parses only the lines in which
a cheap byte pattern finds a tag. It never stores the whole file.
"""

from __future__ import annotations

import gzip
import re
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import IO

from chattagcite import patterns

_TUPLE = re.compile(rb"\((\d+),(\d+),'((?:[^'\\]|\\.)*)','((?:[^'\\]|\\.)*)'\)")
_ESCAPES = {
    b"0": b"\x00",
    b"n": b"\n",
    b"r": b"\r",
    b"t": b"\t",
    b"b": b"\b",
    b"Z": b"\x1a",
}
_ESC = re.compile(rb"\\(.)", re.S)
_CREATE = re.compile(rb"CREATE TABLE `externallinks` \((.*?)\n\)", re.S)
EXPECTED_COLUMNS = ["el_id", "el_from", "el_to_domain_index", "el_to_path"]


def unescape(raw: bytes) -> bytes:
    """Undo mysqldump's backslash escapes."""
    if b"\\" not in raw:
        return raw
    return _ESC.sub(lambda m: _ESCAPES.get(m.group(1), m.group(1)), raw)


def _decode(raw: bytes) -> str:
    return unescape(raw).decode("utf-8", errors="replace")


def reverse_host(index_host: str) -> str:
    """``com.example.www.`` -> ``www.example.com``; ``V4.1.2.3.4.`` -> ``1.2.3.4``."""
    host = index_host[:-1] if index_host.endswith(".") else index_host
    if host.startswith("V4."):
        return host[3:]
    if host.startswith("V6."):
        return "[" + ":".join(host[3:].split(".")) + "]"
    return ".".join(reversed(host.split(".")))


def rebuild_url(domain_index: str, path: str) -> str:
    """Rebuild a URL from ``el_to_domain_index`` and ``el_to_path``."""
    if "://" in domain_index:
        scheme, rest = domain_index.split("://", 1)
        prefix = f"{scheme}://"
    elif domain_index.startswith("//"):
        prefix, rest = "//", domain_index[2:]
    elif ":" in domain_index:  # mailto:, news: and the like
        scheme, rest = domain_index.split(":", 1)
        prefix = f"{scheme}:"
    else:
        prefix, rest = "", domain_index
    port = ""
    if not rest.startswith("V6.") and ":" in rest:
        rest, port = rest.rsplit(":", 1)
        port = f":{port}"
    if "@" in rest:  # mailto: the index is "domain.reversed.@user"
        dom, user = rest.split("@", 1)
        return f"{prefix}{user}@{reverse_host(dom)}{port}{path}"
    return f"{prefix}{reverse_host(rest)}{port}{path}"


def columns(header: bytes) -> list[str]:
    """The column names of ``externallinks`` from the dump's CREATE TABLE statement."""
    m = _CREATE.search(header)
    if not m:
        return []
    names = []
    for line in m.group(1).splitlines():
        line = line.strip()
        if line.startswith(b"`"):
            names.append(line.split(b"`")[1].decode())
    return names


@dataclass(frozen=True)
class Row:
    """One ``externallinks`` row with its rebuilt URL."""

    el_id: int
    page_id: int
    domain_index: str
    path: str

    @property
    def url(self) -> str:
        return rebuild_url(self.domain_index, self.path)


def parse_insert(line: bytes) -> Iterator[Row]:
    """Every row of one ``INSERT INTO `externallinks` VALUES ...`` line."""
    for m in _TUPLE.finditer(line):
        yield Row(int(m.group(1)), int(m.group(2)), _decode(m.group(3)), _decode(m.group(4)))


@dataclass
class FilterStats:
    """What one pass over a dump found."""

    lines: int = 0
    insert_lines: int = 0
    rows_total: int = 0
    candidate_lines: int = 0
    matched_rows: int = 0
    compressed_bytes: int = 0
    uncompressed_bytes: int = 0
    seconds: float = 0.0
    columns: tuple[str, ...] = ()


def count_rows(line: bytes) -> int:
    """Rows in a line, counted cheaply (one more than the tuple separators; 0 if none)."""
    if not (line.startswith(b"(") or b"VALUES (" in line[:64]):
        return 0
    return line.count(b"),(") + 1


def filter_lines(
    lines: Iterable[bytes], stats: FilterStats, count_all: bool = True
) -> Iterator[tuple[Row, list[patterns.Match]]]:
    """Keep only the rows whose rebuilt URL carries a tag."""
    header = b""
    for line in lines:
        stats.lines += 1
        stats.uncompressed_bytes += len(line)
        # Two layouts: older dumps put many rows on each INSERT line; the dumps of December
        # 2026 on put "INSERT INTO ... VALUES" on its own line and then one row per line.
        if line.startswith(b"INSERT INTO"):
            stats.insert_lines += 1
        elif not line.startswith(b"("):
            if not stats.columns and len(header) < 20000:
                header += line
                cols = columns(header)
                if cols:
                    stats.columns = tuple(cols)
            continue
        if count_all:
            stats.rows_total += count_rows(line)
        if not patterns.PREFILTER.search(line):
            continue
        stats.candidate_lines += 1
        for row in parse_insert(line):
            if not patterns.PREFILTER.search(row.path.encode("utf-8", "replace")):
                continue
            found = patterns.find(row.url)
            if found:
                stats.matched_rows += 1
                yield row, found


def filter_gzip(fileobj: IO[bytes], stats: FilterStats) -> Iterator[tuple[Row, list]]:
    """Decompress a gzip stream on the fly and filter it; ``stats`` gains the timing."""
    start = time.monotonic()
    with gzip.GzipFile(fileobj=fileobj) as gz:
        yield from filter_lines(gz, stats)
    stats.seconds = time.monotonic() - start
