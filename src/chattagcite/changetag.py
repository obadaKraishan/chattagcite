"""The ``change_tag`` and ``change_tag_def`` tables of a MediaWiki SQL dump.

``change_tag_def`` names each edit tag (``ctd_id``, ``ctd_name``, ``ctd_user_defined``,
``ctd_count``). ``change_tag`` links a tag to a revision, a recent change or a log entry
(``ct_id``, ``ct_rc_id``, ``ct_log_id``, ``ct_rev_id``, ``ct_params``, ``ct_tag_id``). The stream
keeps only the rows of one tag: a byte search for ``,<id>)`` finds the candidates, and only the
row around each is parsed. No row names a person: these tables hold ids only.
"""

from __future__ import annotations

import hashlib
import re
import time
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import IO

from chattagcite.sqldump import columns, unescape

_STR = rb"'(?:[^'\\]|\\.)*'"
_DEF = re.compile(rb"\((\d+),(" + _STR + rb"),(\d+),(\d+)\)")
_NUM = rb"(\d+|NULL)"
_CT = re.compile(
    rb"\((\d+)," + _NUM + rb"," + _NUM + rb"," + _NUM + rb",(NULL|" + _STR + rb"),(\d+)\)"
)
CT_COLUMNS = ["ct_id", "ct_rc_id", "ct_log_id", "ct_rev_id", "ct_params", "ct_tag_id"]
CTD_COLUMNS = ["ctd_id", "ctd_name", "ctd_user_defined", "ctd_count"]


@dataclass(frozen=True)
class TagDef:
    """One edit tag's definition."""

    id: int
    name: str
    user_defined: bool
    count: int


def parse_defs(sql: bytes) -> list[TagDef]:
    """Every row of a ``change_tag_def`` dump (decompressed)."""
    out = []
    for m in _DEF.finditer(sql):
        name = unescape(m.group(2)[1:-1]).decode("utf-8", "replace")
        out.append(TagDef(int(m.group(1)), name, m.group(3) == b"1", int(m.group(4))))
    return out


@dataclass(frozen=True)
class TagRow:
    """One ``change_tag`` row of the kept tag."""

    ct_id: int
    rc_id: int | None
    log_id: int | None
    rev_id: int | None


@dataclass
class TagStats:
    """What one pass over ``change_tag`` found."""

    compressed_bytes: int = 0
    uncompressed_bytes: int = 0
    rows_total: int = 0
    kept: int = 0
    fallbacks: int = 0
    sha1: str = ""
    seconds: float = 0.0
    columns: tuple[str, ...] = ()
    dump_completed: str = ""


def _num(raw: bytes) -> int | None:
    return None if raw == b"NULL" else int(raw)


def _rows_with_tag(buf: bytes, needle: bytes, stats: TagStats) -> Iterator[TagRow]:
    pos = buf.find(needle)
    last = -1
    while pos != -1:
        if pos >= last and buf[pos + len(needle) : pos + len(needle) + 1] in (b",", b";", b"\n"):
            start = buf.rfind(b"(", 0, pos)
            m = _CT.match(buf, start) if start != -1 else None
            if m is None or m.end() != pos + len(needle):
                stats.fallbacks += 1
                line_start = buf.rfind(b"\n", 0, pos) + 1
                m = next(
                    (
                        x
                        for x in _CT.finditer(buf, line_start, pos + len(needle))
                        if x.end() == pos + len(needle)
                    ),
                    None,
                )
            if m is not None:
                last = m.end()
                stats.kept += 1
                yield TagRow(int(m.group(1)), _num(m.group(2)), _num(m.group(3)), _num(m.group(4)))
        pos = buf.find(needle, pos + 1)


def filter_tag(
    fileobj: IO[bytes], tag_id: int, stats: TagStats, block: int = 1 << 20
) -> Iterator[TagRow]:
    """Stream a gzip ``change_tag`` dump and keep the rows whose ``ct_tag_id`` is ``tag_id``."""
    start = time.monotonic()
    needle = b"," + str(tag_id).encode() + b")"
    sha = hashlib.sha1()
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    carry = b""
    header = b""
    while True:
        comp = fileobj.read(block)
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
        stats.rows_total += part.count(b"),(") + part.count(b"\n(") + part.startswith(b"(")
        stats.rows_total += part.count(b"VALUES (")
        if not stats.columns and len(header) < 200_000:
            header += part[:200_000]
            cols = columns(header, "change_tag")
            if cols:
                stats.columns = tuple(cols)
        m = re.search(rb"-- Dump completed on (\d{4}-\d\d-\d\d)\s+(\d{1,2}):(\d\d):(\d\d)", part)
        if m:
            day, hh, mm, ss = (g.decode() for g in m.groups())
            stats.dump_completed = f"{day} {int(hh):02d}:{mm}:{ss}"
        yield from _rows_with_tag(part, needle, stats)
        if final:
            break
    stats.sha1 = sha.hexdigest()
    stats.seconds = time.monotonic() - start
