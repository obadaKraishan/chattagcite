"""Read the namespace and title of chosen page ids from a ``page`` table SQL dump.

The ``page`` table starts each row with ``page_id``, ``page_namespace`` and ``page_title``,
and the dump lists rows in page-id order. The stream decompresses blocks of whole lines, reads
the first and last page id of each block, and looks only for the wanted ids in that range, so it
parses a handful of rows per block. Nothing else from the file is kept, and the title of a page
in the user namespaces (2 and 3) is dropped as it is read: a user page's title is a username.
"""

from __future__ import annotations

import hashlib
import re
import time
import zlib
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import IO

from chattagcite.sqldump import columns, unescape

USER_NAMESPACES = frozenset({2, 3})
EXPECTED = ["page_id", "page_namespace", "page_title"]
_ROW = re.compile(rb"\((\d+),(-?\d+),'((?:[^'\\]|\\.)*)',")
_START = re.compile(rb"(?:\n|\),|VALUES )\((\d+),")


@dataclass(frozen=True)
class PageRow:
    page_id: int
    namespace: int
    title: str  # empty in the user namespaces


@dataclass
class PageStats:
    compressed_bytes: int = 0
    uncompressed_bytes: int = 0
    found: int = 0
    sha1: str = ""
    seconds: float = 0.0
    columns: tuple[str, ...] = ()


def _rows_in(buf: bytes, wanted: list[int], stats: PageStats) -> Iterator[PageRow]:
    starts = [int(m.group(1)) for m in (_START.search(buf), _last_start(buf)) if m]
    if not starts:
        return
    lo, hi = min(starts), max(starts)
    for pid in wanted[bisect_left(wanted, lo) : bisect_right(wanted, hi)]:
        needle = b"(" + str(pid).encode() + b","
        pos = buf.find(needle)
        while pos != -1:
            before = buf[max(0, pos - 7) : pos]
            if before.endswith((b"\n", b"),", b"VALUES ")):
                m = _ROW.match(buf, pos)
                if m:
                    ns = int(m.group(2))
                    title = (
                        ""
                        if ns in USER_NAMESPACES
                        else unescape(m.group(3)).decode("utf-8", "replace")
                    )
                    stats.found += 1
                    yield PageRow(pid, ns, title.replace("_", " "))
                    break
            pos = buf.find(needle, pos + 1)


def _last_start(buf: bytes) -> re.Match | None:
    """The last row start in ``buf`` (searched from the end, a little at a time)."""
    span = 4096
    while True:
        tail_from = max(0, len(buf) - span)
        found = list(_START.finditer(buf, tail_from))
        if found:
            return found[-1]
        if tail_from == 0:
            return None
        span *= 4


def filter_ids(fileobj: IO[bytes], ids: Iterable[int], stats: PageStats) -> Iterator[PageRow]:
    """Stream a gzip ``page`` dump and yield the rows of ``ids`` (namespace and title)."""
    start = time.monotonic()
    wanted = sorted(set(ids))
    sha = hashlib.sha1()
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    carry = b""
    header = b""
    while True:
        comp = fileobj.read(1 << 20)
        final = not comp
        if comp:
            sha.update(comp)
            stats.compressed_bytes += len(comp)
            data = dec.decompress(comp)
            while dec.eof and dec.unused_data:
                rest = dec.unused_data
                dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
                data += dec.decompress(rest)
        else:
            data = dec.flush()
        buf = carry + data
        if final and not buf:
            break
        cut = len(buf) - 1 if final else buf.rfind(b"\n")
        if cut == -1:
            carry = buf
            continue
        part, carry = buf[: cut + 1], buf[cut + 1 :]
        stats.uncompressed_bytes += len(part)
        if not stats.columns and len(header) < 200_000:
            header += part[:200_000]
            cols = columns(header, "page")
            if cols:
                stats.columns = tuple(cols)
        yield from _rows_in(b"\n" + part, wanted, stats)
        if final:
            break
    stats.sha1 = sha.hexdigest()
    stats.seconds = time.monotonic() - start
