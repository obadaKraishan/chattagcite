"""The externallinks SQL parser, the URL rebuild and the streaming filter (synthetic rows)."""

import gzip
import io

import pytest

from chattagcite import sqldump

HEADER = b"""-- MySQL dump
DROP TABLE IF EXISTS `externallinks`;
CREATE TABLE `externallinks` (
  `el_id` int(10) unsigned NOT NULL AUTO_INCREMENT,
  `el_from` int(10) unsigned NOT NULL DEFAULT 0,
  `el_to_domain_index` varbinary(255) NOT NULL DEFAULT '',
  `el_to_path` blob DEFAULT NULL,
  PRIMARY KEY (`el_id`)
) ENGINE=InnoDB;
"""

ROWS = (
    b"INSERT INTO `externallinks` VALUES "
    b"(1,10,'https://com.example.www.','/a?utm_source=chatgpt.com'),"
    b"(2,10,'https://org.example.','/b?x=1'),"
    b"(3,11,'http://com.example.:8080','/c?x=1&utm_source=copilot.com'),"
    b"(4,12,'https://org.archive.web.','/web/2025/https://e.com/?utm_source=openai'),"
    b"(5,13,'https://com.example.','/it\\'s?utm_source=twitter');\n"
)


@pytest.mark.parametrize(
    ("index", "path", "url"),
    [
        ("https://com.example.www.", "/a", "https://www.example.com/a"),
        ("http://com.example.:8080", "/a", "http://example.com:8080/a"),
        ("//com.example.", "/a", "//example.com/a"),
        ("http://V4.127.0.0.1.", "/", "http://127.0.0.1/"),
        ("http://V6.2001.db8.0.0.0.0.0.1.", "/", "http://[2001:db8:0:0:0:0:0:1]/"),
        ("mailto:com.example.@info", "", "mailto:info@example.com"),
        ("news:org.example.", "", "news:example.org"),
    ],
)
def test_rebuild_url(index: str, path: str, url: str) -> None:
    assert sqldump.rebuild_url(index, path) == url


def test_columns() -> None:
    assert sqldump.columns(HEADER) == sqldump.EXPECTED_COLUMNS
    assert sqldump.columns(b"no table here") == []


def test_parse_insert_and_unescape() -> None:
    rows = list(sqldump.parse_insert(ROWS))
    assert [r.el_id for r in rows] == [1, 2, 3, 4, 5]
    assert rows[4].path == "/it's?utm_source=twitter"
    assert rows[0].url == "https://www.example.com/a?utm_source=chatgpt.com"
    assert sqldump.unescape(b"a\\nb\\\\c\\0") == b"a\nb\\c\x00"
    assert sqldump.count_rows(ROWS) == 5


def test_filter_gzip() -> None:
    data = gzip.compress(HEADER + ROWS + b"INSERT INTO `externallinks` VALUES (9,9,'a','/b');\n")
    stats = sqldump.FilterStats()
    found = list(sqldump.filter_gzip(io.BytesIO(data), stats))
    assert [(r.el_id, [m.tag for m in ms]) for r, ms in found] == [
        (1, ["chatgpt"]),
        (3, ["copilot"]),
        (4, ["openai"]),
    ]
    assert found[2][1][0].wrapper == "archive"
    assert stats.columns == tuple(sqldump.EXPECTED_COLUMNS)
    assert (stats.insert_lines, stats.rows_total, stats.candidate_lines) == (2, 6, 1)
    assert stats.matched_rows == 3
    assert stats.seconds >= 0


def test_filter_one_row_per_line() -> None:
    """The layout of the dumps of December 2026: one row per line after the INSERT line."""
    body = (
        b"INSERT INTO `externallinks` VALUES\n"
        b"(1,10,'https://com.example.www.','/a?utm_source=chatgpt.com'),\n"
        b"(2,10,'https://org.example.','/b?x=1'),\n"
        b"(3,11,'https://com.example.','/c?utm_source=openai');\n"
    )
    stats = sqldump.FilterStats()
    found = list(sqldump.filter_gzip(io.BytesIO(gzip.compress(HEADER + body)), stats))
    assert [r.el_id for r, _ in found] == [1, 3]
    assert (stats.insert_lines, stats.rows_total, stats.candidate_lines) == (1, 3, 2)
    assert sqldump.count_rows(b"INSERT INTO `externallinks` VALUES\n") == 0


def _fast(data: bytes, block: int = sqldump.BLOCK) -> tuple[list, sqldump.FilterStats]:
    stats = sqldump.FilterStats()
    found = list(sqldump.filter_blocks(io.BytesIO(data), stats, block=block))
    return found, stats


TAIL = b"\n-- Dump completed on 2026-12-01  3:24:32\n"


@pytest.mark.parametrize("block", [7, 64, sqldump.BLOCK])
def test_filter_blocks_matches_filter_gzip(block: int) -> None:
    """Same rows and counts as the line filter, on both layouts, whatever the block size."""
    one_per_line = (
        b"INSERT INTO `externallinks` VALUES\n"
        b"(6,10,'https://com.example.www.','/a?utm_source=chatgpt.com'),\n"
        b"(7,10,'https://org.example.','/b?x=1'),\n"
        b"(8,11,'https://com.example.','/c?UTM_SOURCE=OPENAI');\n"
    )
    raw = HEADER + ROWS + one_per_line + TAIL
    data = gzip.compress(raw)
    slow_stats = sqldump.FilterStats()
    slow = list(sqldump.filter_gzip(io.BytesIO(data), slow_stats))
    fast, stats = _fast(data, block)
    assert [(r, ms) for r, ms in fast] == [(r, ms) for r, ms in slow]
    assert [r.el_id for r, _ in fast] == [1, 3, 4, 6, 8]
    assert stats.rows_total == slow_stats.rows_total == 8
    assert stats.insert_lines == slow_stats.insert_lines == 2
    assert stats.columns == tuple(sqldump.EXPECTED_COLUMNS)
    assert stats.dump_completed == "2026-12-01 03:24:32"
    assert stats.uncompressed_bytes == len(raw)
    import hashlib

    assert stats.sha1 == hashlib.sha1(data).hexdigest()
    assert stats.compressed_bytes == len(data)


def test_filter_blocks_string_with_separator_and_members() -> None:
    """A "),(" inside a URL, two tags in one row, and a file of two gzip members."""
    rows = (
        b"INSERT INTO `externallinks` VALUES "
        b"(1,10,'https://com.example.','/a),(b?utm_source=chatgpt.com&x=utm_source=openai'),"
        b"(2,10,'https://com.example.','/q?utm_source=copilot.com');\n"
    )
    data = gzip.compress(HEADER) + gzip.compress(rows + TAIL)
    found, stats = _fast(data)
    assert [(r.el_id, [m.tag for m in ms]) for r, ms in found] == [
        (1, ["chatgpt"]),
        (2, ["copilot"]),
    ]
    assert found[0][0].path == "/a),(b?utm_source=chatgpt.com&x=utm_source=openai"
    assert stats.columns == tuple(sqldump.EXPECTED_COLUMNS)


def test_filter_blocks_no_trailing_newline_and_fallback() -> None:
    # A row whose tuple cannot be found from the separators goes to the whole-line fallback.
    stats = sqldump.FilterStats()
    buf = b"(1,10,'https://com.example.','/a?utm_source=chatgpt.com')"
    m = sqldump._row_at(b"x" + buf, 1, 30, stats)
    assert m is not None and m.group(1) == b"1"
    junk = sqldump._row_at(b"no row here utm_source=chatgpt.com\n", 0, 12, stats)
    assert junk is None and stats.fallbacks == 1
    line = b"garbage (1,10,'https://com.example.','/a?utm_source=chatgpt.com')\n"
    m = sqldump._row_at(line, 0, line.index(b"utm_source"), stats)
    assert m is not None and m.group(1) == b"1" and stats.fallbacks == 2
    found, stats = _fast(gzip.compress(HEADER + ROWS.rstrip(b"\n")))
    assert [r.el_id for r, _ in found] == [1, 3, 4]


LOCAL = sqldump.__file__  # anchor for the repository root
FILES = [
    ("fywiki", "20260301"),
    ("fywiki", "20261201"),
    ("kywiki", "20260301"),
    ("kywiki", "20261201"),
    ("slwiki", "20260301"),
    ("slwiki", "20261201"),
]


@pytest.mark.parametrize(("wiki", "run"), FILES)
def test_filter_blocks_on_real_files(wiki: str, run: str) -> None:
    """On S1's six files (on the external drive; skipped when it is absent)."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    path = root / "data" / "raw" / "dumps" / wiki / run / f"{wiki}-{run}-externallinks.sql.gz"
    if not path.exists():
        pytest.skip("the drive with S1's files is not mounted")
    slow_stats, fast_stats = sqldump.FilterStats(), sqldump.FilterStats()
    with path.open("rb") as fh:
        slow = [(r, ms) for r, ms in sqldump.filter_gzip(fh, slow_stats)]
    with path.open("rb") as fh:
        fast = [(r, ms) for r, ms in sqldump.filter_blocks(fh, fast_stats)]
    assert fast == slow
    assert fast_stats.rows_total == slow_stats.rows_total
    assert fast_stats.columns == slow_stats.columns
    assert fast_stats.dump_completed.startswith(f"{run[:4]}-{run[4:6]}")
