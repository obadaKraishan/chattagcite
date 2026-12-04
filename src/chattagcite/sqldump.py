"""Read the ``externallinks`` table from a MediaWiki SQL dump, and rebuild its URLs.

Since MediaWiki 1.41 a row holds ``el_id``, ``el_from`` (the page id), ``el_to_domain_index``
(the protocol and the host with its labels reversed, ending in a dot, then the port) and
``el_to_path`` (the path, query and fragment). For example ``https://com.example.www.`` and
``/a?b=1`` give ``https://www.example.com/a?b=1``.

The streaming filter reads the gzip file once and parses only the rows in which a cheap byte
search finds a tag. It never stores the whole file. ``filter_gzip`` goes line by line;
``filter_blocks`` works on blocks of about a megabyte, finds the candidates with a plain byte
search, parses only the row around each one, and computes the file's SHA-1 on the way: it gives
the same rows and counts, several times faster.
"""

from __future__ import annotations

import gzip
import hashlib
import re
import time
import zlib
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


def _create_re(table: str) -> re.Pattern[bytes]:
    return re.compile(rb"CREATE TABLE `" + re.escape(table.encode()) + rb"` \((.*?)\n\)", re.S)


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


def columns(header: bytes, table: str = "externallinks") -> list[str]:
    """The column names of ``table`` from the dump's CREATE TABLE statement."""
    pattern = _CREATE if table == "externallinks" else _create_re(table)
    m = pattern.search(header)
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
    sha1: str = ""
    dump_completed: str = ""
    fallbacks: int = 0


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


#: Decompressed bytes handled at a time by ``filter_blocks``.
BLOCK = 1 << 20
_NEEDLE = b"utm_source"
#: The same test as ``patterns.PREFILTER``, on lower-cased bytes, anchored at ``utm_source``.
_VALUE_AT = re.compile(
    rb"utm_source(?:=|%3d)(?:"
    + b"|".join(re.escape(t.value.lower().encode()) for t in patterns.ALL)
    + rb")"
)
_COMPLETED = re.compile(rb"-- Dump completed on (\d{4}-\d\d-\d\d)\s+(\d{1,2}):(\d\d):(\d\d)")


def _row_at(buf: bytes, line_start: int, pos: int, stats: FilterStats) -> re.Match | None:
    """The row tuple of ``buf`` that holds byte ``pos`` (in the line starting at line_start)."""
    head = buf.find(b"VALUES (", line_start, pos)
    floor = head + 7 if head != -1 else line_start
    cut = pos
    for _ in range(8):
        j = buf.rfind(b"),(", floor, cut)
        start = j + 2 if j != -1 else floor
        m = _TUPLE.match(buf, start)
        if m and m.end() > pos:
            return m
        if j == -1:
            break
        cut = j  # the "),(" was inside a string: look further back
    stats.fallbacks += 1
    end = buf.find(b"\n", pos)
    for m in _TUPLE.finditer(buf, line_start, end if end != -1 else len(buf)):
        if m.start() <= pos < m.end():
            return m
    return None


def _scan(
    buf: bytes, stats: FilterStats, header: bytearray | None = None
) -> Iterator[tuple[Row, list[patterns.Match]]]:
    """Rows of a block of whole lines whose URL carries a tag; counts go to ``stats``.

    ``header`` gathers the first bytes of the file until the column names are found.
    """
    stats.uncompressed_bytes += len(buf)
    stats.lines += buf.count(b"\n")
    stats.insert_lines += buf.count(b"\nINSERT INTO") + buf.startswith(b"INSERT INTO")
    stats.rows_total += (
        buf.count(b"),(") + buf.count(b"\n(") + buf.startswith(b"(") + buf.count(b"VALUES (")
    )
    if not stats.columns and header is not None and len(header) < 200_000:
        header += buf[: 200_000 - len(header)]
        cols = columns(bytes(header))
        if cols:
            stats.columns = tuple(cols)
    if b"-- Dump completed on" in buf:
        m = _COMPLETED.search(buf)
        if m:
            day, hh, mm, ss = (g.decode() for g in m.groups())
            stats.dump_completed = f"{day} {int(hh):02d}:{mm}:{ss}"
    low = buf.lower()
    pos = low.find(_NEEDLE)
    last_end = -1
    while pos != -1:
        if pos >= last_end and _VALUE_AT.match(low, pos):
            line_start = buf.rfind(b"\n", 0, pos) + 1
            m = _row_at(buf, line_start, pos, stats)
            if m is not None and m.start() >= last_end:
                last_end = m.end()
                stats.candidate_lines += 1
                row = Row(
                    int(m.group(1)), int(m.group(2)), _decode(m.group(3)), _decode(m.group(4))
                )
                if patterns.PREFILTER.search(row.path.encode("utf-8", "replace")):
                    found = patterns.find(row.url)
                    if found:
                        stats.matched_rows += 1
                        yield row, found
        pos = low.find(_NEEDLE, pos + 1)


def filter_blocks(
    fileobj: IO[bytes], stats: FilterStats, block: int = BLOCK
) -> Iterator[tuple[Row, list[patterns.Match]]]:
    """Decompress a gzip stream in blocks and keep the tagged rows; SHA-1 of the gzip bytes.

    Reads every gzip member (a file may hold several). ``stats`` gains the counts, the
    columns, the SHA-1, the "Dump completed" time and the timing.
    """
    start = time.monotonic()
    sha = hashlib.sha1()
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    carry = b""
    header = bytearray()
    while True:
        comp = fileobj.read(block)
        if not comp:
            break
        sha.update(comp)
        stats.compressed_bytes += len(comp)
        data = dec.decompress(comp)
        while dec.eof and dec.unused_data:  # another gzip member follows
            rest = dec.unused_data
            dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
            data += dec.decompress(rest)
        buf = carry + data
        cut = buf.rfind(b"\n")
        if cut == -1:
            carry = buf
            continue
        carry = buf[cut + 1 :]
        yield from _scan(buf[: cut + 1], stats, header)
    tail = carry + dec.flush()
    if tail:
        yield from _scan(tail if tail.endswith(b"\n") else tail + b"\n", stats, header)
        stats.uncompressed_bytes -= 0 if tail.endswith(b"\n") else 1
        stats.lines -= 0 if tail.endswith(b"\n") else 1
    stats.sha1 = sha.hexdigest()
    stats.seconds = time.monotonic() - start
