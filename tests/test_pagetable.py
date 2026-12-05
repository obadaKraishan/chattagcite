"""Namespaces and titles of chosen page ids from a page-table dump (synthetic rows)."""

import gzip
import hashlib
import io

from chattagcite import pagetable

HEADER = b"""CREATE TABLE `page` (
  `page_id` int(10) unsigned NOT NULL AUTO_INCREMENT,
  `page_namespace` int(11) NOT NULL DEFAULT 0,
  `page_title` varbinary(255) NOT NULL DEFAULT '',
  `page_is_redirect` tinyint(1) unsigned NOT NULL DEFAULT 0,
  PRIMARY KEY (`page_id`)
) ENGINE=InnoDB;
"""
OLD = (
    b"INSERT INTO `page` VALUES (1,0,'Main_Page',0),(2,2,'Some_user',0),"
    b"(3,0,'A(4,0,\\'x\\'',0),(4,118,'Draft_x',0);\n"
    b"INSERT INTO `page` VALUES (7,1,'Talk_page',0),(9,0,'L\\'Aquila',1);\n"
)
NEW = b"INSERT INTO `page` VALUES\n(10,0,'Ten',0),\n(11,3,'User_talk',0),\n(12,0,'Twelve',0);\n"


def run(data: bytes, ids, block: int | None = None):
    stats = pagetable.PageStats()
    rows = list(pagetable.filter_ids(io.BytesIO(data), ids, stats))
    return rows, stats


def test_filter_ids_both_layouts() -> None:
    data = gzip.compress(HEADER + OLD + NEW)
    rows, stats = run(data, [12, 2, 4, 9, 11, 99])
    got = {r.page_id: (r.namespace, r.title) for r in rows}
    assert got == {
        2: (2, ""),
        4: (118, "Draft x"),
        9: (0, "L'Aquila"),
        11: (3, ""),
        12: (0, "Twelve"),
    }
    assert stats.found == 5 and stats.columns[:3] == tuple(pagetable.EXPECTED)
    assert stats.sha1 == hashlib.sha1(data).hexdigest()


def test_id_inside_a_title_is_not_a_row() -> None:
    rows, _ = run(gzip.compress(HEADER + OLD), [4])
    assert [(r.page_id, r.namespace) for r in rows] == [(4, 118)]


def test_empty_and_no_trailing_newline() -> None:
    rows, _ = run(gzip.compress(b""), [1])
    assert rows == []
    rows, _ = run(gzip.compress(b"INSERT INTO `page` VALUES (5,0,'Five',0);"), [5])
    assert [r.title for r in rows] == ["Five"]
