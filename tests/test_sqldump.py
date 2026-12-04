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
