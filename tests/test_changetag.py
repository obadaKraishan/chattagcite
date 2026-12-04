"""change_tag and change_tag_def from a SQL dump (synthetic rows)."""

import gzip
import hashlib
import io

import pytest

from chattagcite import changetag

DEF_SQL = b"""CREATE TABLE `change_tag_def` (
  `ctd_id` int(10) unsigned NOT NULL AUTO_INCREMENT,
  `ctd_name` varbinary(255) NOT NULL,
  `ctd_user_defined` tinyint(1) NOT NULL,
  `ctd_count` bigint(20) unsigned NOT NULL DEFAULT 0,
  PRIMARY KEY (`ctd_id`)
) ENGINE=InnoDB;
INSERT INTO `change_tag_def` VALUES (1,'mw-undo',0,500),(12,'AI \\'citation\\' tag',1,11345),
(3,'visualeditor',0,9);
"""

CT_SQL = (
    b"""CREATE TABLE `change_tag` (
  `ct_id` int(10) unsigned NOT NULL AUTO_INCREMENT,
  `ct_rc_id` int(10) unsigned DEFAULT NULL,
  `ct_log_id` int(10) unsigned DEFAULT NULL,
  `ct_rev_id` int(10) unsigned DEFAULT NULL,
  `ct_params` blob DEFAULT NULL,
  `ct_tag_id` int(10) unsigned NOT NULL,
  PRIMARY KEY (`ct_id`)
) ENGINE=InnoDB;
INSERT INTO `change_tag` VALUES (1,10,NULL,100,NULL,12),(2,11,NULL,101,NULL,1),"""
    b"""\
(3,NULL,NULL,102,'x,12)',3),(4,12,NULL,103,NULL,112);
INSERT INTO `change_tag` VALUES
(5,NULL,NULL,104,'x(a',12),
(6,13,NULL,NULL,NULL,12);
-- Dump completed on 2026-12-03  9:01:02
"""
)


def test_parse_defs() -> None:
    defs = changetag.parse_defs(DEF_SQL)
    assert [(d.id, d.name, d.user_defined, d.count) for d in defs] == [
        (1, "mw-undo", False, 500),
        (12, "AI 'citation' tag", True, 11345),
        (3, "visualeditor", False, 9),
    ]


@pytest.mark.parametrize("block", [5, 64, 1 << 20])
def test_filter_tag(block: int) -> None:
    data = gzip.compress(CT_SQL)
    stats = changetag.TagStats()
    rows = list(changetag.filter_tag(io.BytesIO(data), 12, stats, block=block))
    assert [(r.ct_id, r.rc_id, r.rev_id) for r in rows] == [
        (1, 10, 100),
        (5, None, 104),
        (6, 13, None),
    ]
    assert stats.rows_total == 6 and stats.kept == 3
    assert stats.columns == tuple(changetag.CT_COLUMNS)
    assert stats.sha1 == hashlib.sha1(data).hexdigest()
    assert stats.dump_completed == "2026-12-03 09:01:02"
    assert stats.fallbacks >= 1  # the row whose params hold "("


def test_filter_tag_without_trailing_newline() -> None:
    body = b"INSERT INTO `change_tag` VALUES (1,10,NULL,100,NULL,12);"
    stats = changetag.TagStats()
    rows = list(changetag.filter_tag(io.BytesIO(gzip.compress(body)), 12, stats))
    assert [r.rev_id for r in rows] == [100]
    stats = changetag.TagStats()
    assert list(changetag.filter_tag(io.BytesIO(gzip.compress(b"")), 12, stats)) == []
