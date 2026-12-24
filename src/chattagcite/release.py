"""The release pack, built and checked locally: Parquet tables, gzipped CSV copies, the
start-here files, the field list and codebook, the data card, the licenses, the citation file,
a manifest and the cover. Nothing here uploads anything.

Layout of a pack (``data/release/<version>/``), as Hugging Face serves it::

    README.md                 the data card (front matter; the configurations point at Parquet)
    00_start_here.csv         the links table for articles, whole, in plain columns
    00_start_here.xlsx        the same with Read me, Start here and Fields sheets
    fields.csv  codebook.csv  LICENSES.md  CITATION.cff  manifest.json
    chattagcite_cover.png     the cover with its name, caption and source line
    data/<table>.parquet      the main format, one file per table
    csv/<table>.csv.gz        a gzipped CSV copy of each table

**What is public.** Six tables: ``links``, ``link_snapshots``, ``counts``,
``enwiki_filter_additions``, ``regimes`` and ``edition_rules``. The link tables carry no
revision id and no time finer than a UTC day (the maintainer's decision 2): ``added_at``,
``removed_at`` and ``timestamp`` become ``added_on`` and ``removed_on``. Rows on pages in
namespaces 2 to 5 (user and project pages, whose titles can name an account) and tagged URLs
whose target is such a page are counted, never listed (``HIDDEN_NAMESPACES``); the card gives
the counts. ``counts`` keeps every namespace, since it lists no page.

**The same rows give the same bytes.** Parquet is written with fixed options; gzip has a fixed
level, no file name and no time; the workbook's times are fixed. ``check`` regenerates every CSV
copy and the start-here CSV from the Parquet files and compares them by SHA-256.

The Kaggle folder (:func:`kaggle`) holds one plain CSV per table, the start-here files, the
field list, the codebook and the licenses; no ``README.md``, no cover image, and its
``dataset-metadata.json`` has no ``image`` key (the cover is set by hand on the website).
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import shutil
import sys
import zipfile
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from chattagcite import __version__, patterns, privacy
from chattagcite.models import FORBIDDEN_COLUMNS

DATASET = "obadakr/chattagcite"
HF_URL = f"https://huggingface.co/datasets/{DATASET}"
KAGGLE_OWNER = "obadakraishan"
KAGGLE_URL = f"https://www.kaggle.com/datasets/{KAGGLE_OWNER}/chattagcite"
REPO_URL = "https://github.com/obadaKraishan/chattagcite"
ORCID = "0009-0007-7180-8620"
#: The Zenodo DOI of the code and documents, all versions (it resolves to the latest).
ZENODO_CONCEPT_DOI = "10.5281/zenodo.24893999"
CC0 = "CC0-1.0"
TRACE = (
    "A tracking tag shows that a link passed through a chatbot's interface. It does not show who "
    "added the link, or that any text was written by AI."
)
STRIPPED = (
    "The link stayed in the article, and only the chatbot's tag was removed from its address. "
    "Editors, tools and bots remove tracking parameters as routine cleanup, and some editions' "
    "edit filters flag them, so a stripped tag says nothing by itself about whether anyone "
    "checked the source. The citation stays, but its trace is gone: later snapshots no longer "
    "count it."
)
TABLES = (
    "links",
    "link_snapshots",
    "counts",
    "enwiki_filter_additions",
    "regimes",
    "edition_rules",
)
LINK_TABLES = ("links", "link_snapshots", "enwiki_filter_additions")
DEFAULT_CONFIG = "links"
HIDDEN_NAMESPACES = frozenset({2, 3, 4, 5})
START_CSV = "00_start_here.csv"
START_XLSX = "00_start_here.xlsx"
FIELDS_CSV = "fields.csv"
CODEBOOK_CSV = "codebook.csv"
COVER = "chattagcite_cover.png"
KAGGLE_COVER = "chattagcite_kaggle.png"
COVER_SIZE = (1600, 800)
WRITE = pacsv.WriteOptions(include_header=False, quoting_style="needed")
GZIP_LEVEL = 9
#: A column that would hold a revision id, by its name.
REV_NAME = re.compile(r"(^|_)(rev|revid|rev_id|revision|revision_id|oldid|diff|curid)(_|$)", re.I)
#: A column that would hold a person, by its name.
PERSON_NAME = re.compile(r"^(user|actor|performer|comment|editor)|^ip$|username", re.I)
#: A time finer than a day, written as text.
TIME_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
CARD_HEADINGS = (
    "Start here",
    "What a tag is",
    "The tables",
    "How a link leaves a page",
    "What is counted and never listed",
    "How good the removal types are",
    "English: the edit filter route",
    "Readers",
    "Edit filters and rules (`edition_rules`)",
    "What an absent row means",
    "The stream job",
    "How the values were made",
    "License and citation",
)

_D = "a date, YYYY-MM-DD (UTC day)"
#: Every public column: (table, column, meaning, allowed values).
FIELDS: tuple[tuple[str, str, str, str], ...] = (
    (
        "links",
        "link_id",
        "The link's id: the first 16 hex digits of SHA-1 of wiki, tab, page id, tab, URL.",
        "16 hex digits",
    ),
    ("links", "wiki", "The Wikipedia edition's database name.", "e.g. enwiki, dewiki"),
    ("links", "page_id", "The page's id in its edition.", "a positive integer"),
    ("links", "namespace", "The page's namespace number (0 is an article).", "see codebook.csv"),
    ("links", "title", "The page's title.", ""),
    ("links", "url", "The tagged link, as the dump stores it.", ""),
    ("links", "host", "The host the link points to.", ""),
    ("links", "tag", "The chatbot tag the URL carries; several joined by |.", "see codebook.csv"),
    ("links", "first_seen", "The first monthly snapshot that holds the link.", _D),
    ("links", "last_seen", "The last monthly snapshot that holds the link.", _D),
    ("links", "snapshots", "How many monthly snapshots hold the link.", "a positive integer"),
    (
        "links",
        "survived_to_first_snapshot",
        "The link is in its edition's first snapshot: it was added earlier and survived to it (links added then and removed before that snapshot are missing).",
        "1 or 0",
    ),
    ("links", "status", "present: in the last snapshot; gone: not in it.", "present, gone"),
    ("links", "page_exists", "The page existed when the tables were built.", "1 or 0"),
    (
        "links",
        "add_status",
        "What the history search found for the adding edit (articles only).",
        "see codebook.csv",
    ),
    ("links", "added_on", "The UTC day of the edit that added the link (articles only).", _D),
    (
        "links",
        "added_before_tag",
        "The adding day is before the tag existed: an error to look into, not a finding.",
        "1 or 0",
    ),
    (
        "links",
        "remove_status",
        "What the history search found for the removing edit (gone article links).",
        "see codebook.csv",
    ),
    (
        "links",
        "removed_on",
        "The UTC day of the edit that removed the link, or of the page's deletion.",
        _D,
    ),
    ("links", "removal_type", "How the link left the page.", "see codebook.csv"),
    (
        "links",
        "removed_by_bot",
        "Whether the account that made the removing edit is in a bot group (the edition's or the global one) when the groups were read, not at the time of the edit: yes, no or unknown (the account is hidden, or the edit cannot be read). The account itself is never kept.",
        "see codebook.csv",
    ),
    (
        "links",
        "views_while_present",
        "Views of the article (all access, user agent) from the adding day to the removal day, or to the last full day for a link still present.",
        "a non-negative integer",
    ),
    (
        "link_snapshots",
        "snapshot",
        "The monthly dump (the 1st of the month) that holds the link.",
        _D,
    ),
    ("link_snapshots", "wiki", "The Wikipedia edition's database name.", ""),
    ("link_snapshots", "page_id", "The page's id.", ""),
    ("link_snapshots", "namespace", "The page's namespace number.", "see codebook.csv"),
    ("link_snapshots", "title", "The page's title.", ""),
    ("link_snapshots", "url", "The tagged link, rebuilt from the dump's columns.", ""),
    ("link_snapshots", "host", "The host the link points to.", ""),
    ("link_snapshots", "tag", "The chatbot tag; several joined by |.", "see codebook.csv"),
    (
        "link_snapshots",
        "placement",
        "Where the tag sits in the URL; several joined by |.",
        "see codebook.csv",
    ),
    (
        "link_snapshots",
        "wrapper",
        "The kind of URL that wraps the tagged one, if any.",
        "see codebook.csv",
    ),
    ("link_snapshots", "exact_case", "The tag is written exactly in lower case.", "1 or 0"),
    (
        "link_snapshots",
        "el_id",
        "The row's id in the edition's externallinks table of that dump (not a revision id).",
        "",
    ),
    ("link_snapshots", "page_exists", "The page existed when the tables were built.", "1 or 0"),
    ("counts", "snapshot", "The monthly dump.", _D),
    ("counts", "wiki", "The edition.", ""),
    ("counts", "tag", "The chatbot tag.", "see codebook.csv"),
    (
        "counts",
        "namespace",
        "The namespace (empty: pages whose namespace is unknown); user and project pages are counted here, never listed elsewhere.",
        "see codebook.csv",
    ),
    ("counts", "links", "Tagged links in that edition, snapshot, tag and namespace.", ""),
    ("counts", "pages", "Pages that hold them.", ""),
    ("counts", "hosts", "Distinct hosts they point to.", ""),
    (
        "counts",
        "new_links",
        "Links not in the edition's previous snapshot (empty in its first).",
        "",
    ),
    (
        "counts",
        "removed_links",
        "Links of the previous snapshot not in this one (empty in its first).",
        "",
    ),
    ("counts", "all_links", "Every external link of the edition in that dump, tagged or not.", ""),
    (
        "enwiki_filter_additions",
        "added_on",
        "The UTC day of the English revision that English edit filter 1346 caught and that added the tagged link.",
        _D,
    ),
    ("enwiki_filter_additions", "page_id", "The page's id.", ""),
    ("enwiki_filter_additions", "namespace", "The page's namespace number.", "see codebook.csv"),
    ("enwiki_filter_additions", "title", "The page's title.", ""),
    ("enwiki_filter_additions", "created_page", "The revision created the page.", "1 or 0"),
    ("enwiki_filter_additions", "url", "The tagged link the revision added.", ""),
    ("enwiki_filter_additions", "host", "The host the link points to.", ""),
    ("enwiki_filter_additions", "tag", "The chatbot tag; several joined by |.", "see codebook.csv"),
    ("enwiki_filter_additions", "placement", "Where the tag sits in the URL.", "see codebook.csv"),
    (
        "enwiki_filter_additions",
        "wrapper",
        "The kind of URL that wraps the tagged one.",
        "see codebook.csv",
    ),
    (
        "enwiki_filter_additions",
        "filter_action",
        "What the filter did on that revision: logged it only, or tagged it.",
        "see codebook.csv",
    ),
    (
        "enwiki_filter_additions",
        "in_change_tag",
        "The revision carries the filter's edit tag in the change_tag table.",
        "1 or 0",
    ),
    (
        "enwiki_filter_additions",
        "reached_snapshot",
        "A monthly snapshot holds the same page and URL.",
        "1 or 0",
    ),
    (
        "enwiki_filter_additions",
        "added_before_tag",
        "The revision is older than its tag (an error to look into).",
        "1 or 0",
    ),
    (
        "enwiki_filter_additions",
        "remove_status",
        "What the history search found for the removal of an article link no snapshot holds.",
        "see codebook.csv",
    ),
    ("enwiki_filter_additions", "removed_on", "The UTC day of the removing edit.", _D),
    ("enwiki_filter_additions", "removal_type", "How the link left the page.", "see codebook.csv"),
    (
        "enwiki_filter_additions",
        "removed_by_bot",
        "Whether the account that made the removing edit is in a bot group (the edition's or the global one) when the groups were read, not at the time of the edit: yes, no or unknown (the account is hidden, or the edit cannot be read). The account itself is never kept.",
        "see codebook.csv",
    ),
    ("regimes", "regime_id", "The regime's id.", ""),
    ("regimes", "chatbot", "The chatbot.", ""),
    ("regimes", "tag", "The tag.", "see codebook.csv"),
    ("regimes", "start", "The first day of the regime, when known.", _D),
    ("regimes", "end", "The last day, when it ended.", _D),
    ("regimes", "change", "What changed in how the chatbot tags its links.", ""),
    ("regimes", "source_url", "The page that says so.", ""),
    ("regimes", "source_title", "That page's title.", ""),
    (
        "regimes",
        "source_kind",
        "primary: the chatbot's maker; secondary: someone else.",
        "primary, secondary",
    ),
    ("regimes", "note", "A note.", ""),
    ("edition_rules", "wiki", "The edition (or meta for the global spam list).", ""),
    ("edition_rules", "rule_kind", "The kind of rule.", "see codebook.csv"),
    ("edition_rules", "rule_id", "The filter's number, or the list rule.", ""),
    ("edition_rules", "description", "The filter's public description, as written.", ""),
    ("edition_rules", "actions", "The filter's actions joined by | (log_only when none).", ""),
    ("edition_rules", "enabled", "The filter is enabled.", "1 or 0"),
    ("edition_rules", "last_edit_on", "The UTC day the filter was last changed.", _D),
    ("edition_rules", "mentions", "The tag words its pattern mentions, joined by |.", ""),
    (
        "edition_rules",
        "tag_in_pattern",
        "Its pattern names a tag's own text (utm_source, chatgpt.com...).",
        "1 or 0",
    ),
    ("edition_rules", "matched_by", "How the rule was found.", "pattern, description, rule"),
    ("edition_rules", "hits", "The filter's hit count, when public.", ""),
    ("edition_rules", "url", "The filter's page.", ""),
    ("edition_rules", "read_on", "The day the rule was read.", _D),
)

NAMESPACES = {
    0: "article",
    1: "talk",
    2: "user (counted, never listed)",
    3: "user talk (counted, never listed)",
    4: "project (counted, never listed)",
    5: "project talk (counted, never listed)",
    6: "file",
    7: "file talk",
    10: "template",
    11: "template talk",
    12: "help",
    13: "help talk",
    14: "category",
    15: "category talk",
    100: "portal (in most editions)",
    101: "portal talk",
    102: "local namespace",
    103: "local namespace talk",
    104: "local namespace",
    118: "draft",
    119: "draft talk",
}
REMOVAL_TYPES = {
    "article_deleted": "The article itself was deleted.",
    "article_redirected": "The article was turned into a redirect to another page.",
    "revert": "The edit undid earlier edits: it carries a revert tag (undo, rollback, manual revert), its text is an earlier version's, or its summary says it undid or reverted.",
    "tag_stripped": STRIPPED,
    "section_removed": "A whole paragraph, list or section went, with the citation in it.",
    "citation_removed": "The citation with the link was removed, or replaced by another source, while the text around it stays.",
    "unknown": "The removing edit could not be read (its text is hidden) or was not found.",
}
BOT_MARKS = {
    "yes": "The removing edit's account is in the edition's or the global bot group (when the groups were read).",
    "no": "Another account, an IP address or a temporary account.",
    "unknown": "The account is hidden, or the removing edit cannot be read.",
}
CODES: dict[str, dict[str, str]] = {
    "removal_type": REMOVAL_TYPES,
    "removed_by_bot": BOT_MARKS,
    "add_status": {
        "found": "The history search found the adding edit.",
        "created_with_link": "The page was created with the link.",
        "filter_route": "English: the adding revision came from edit filter 1346's route and was checked to hold the link.",
        "not_in_source": "The link is not in the page's text (a template adds it, or the text writes it differently).",
        "added_before_earliest": "The link was there before the earliest revision searched.",
        "hidden_text": "A revision's text is hidden.",
        "no_revisions": "The page has no revisions to read.",
        "add_rev_not_listed": "The adding revision was not in the page's listed revisions.",
        "page_missing": "The page no longer exists.",
    },
    "remove_status": {
        "found": "The removing edit was found.",
        "still_in_source": "The link is still in the page's text (a snapshot missed it, or it came back).",
        "no_revision_after": "No revision after the last one holding the link.",
        "hidden_text": "A revision's text is hidden.",
        "page_missing": "The page no longer exists (its deletion is the removal).",
        "skipped": "Not searched.",
    },
    "status": {"present": "In the last snapshot.", "gone": "Not in the last snapshot."},
    "placement": {
        "first_param": "The tag is the URL's first query parameter.",
        "later_param": "The tag is a later query parameter.",
        "fragment": "The tag sits in the URL's fragment (after #).",
        "nested": "The tag is inside another URL that this one wraps (percent-encoded).",
    },
    "wrapper": {
        "none": "No wrapping URL.",
        "archive": "An archive copy (Wayback Machine, archive.today...).",
        "amp": "An AMP or cached copy.",
        "redirect": "A redirector's URL.",
    },
    "filter_action": {
        "log_only": "The filter only logged the revision (to 19 July 2025).",
        "tag": "The filter tagged the revision (from 20 July 2025).",
        "unknown": "Not known.",
    },
    "rule_kind": {
        "edit_filter": "A public edit filter.",
        "spam_blacklist": "A rule of the edition's spam blacklist.",
        "spam_whitelist": "A rule of the edition's spam whitelist.",
        "global_spam_blacklist": "A rule of Meta's global spam blacklist.",
    },
    "namespace": {str(k): v for k, v in NAMESPACES.items()},
    "tag": {
        t.key: f"{t.text} ({t.chatbot}{'' if t.core else '; a probe tag, checked in the largest editions'})"
        for t in patterns.ALL
    },
}


class ReleaseError(RuntimeError):
    """The pack breaks a release rule."""


# -- bytes ------------------------------------------------------------------------------------


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def csv_bytes(table: pa.Table) -> bytes:
    """The rows as CSV text: a header of the column names, booleans as 1 and 0, empty cells for
    no value, dates as YYYY-MM-DD, cells quoted only when they must be."""
    cols = [
        pc.cast(table[f.name], pa.int8()) if pa.types.is_boolean(f.type) else table[f.name]
        for f in table.schema
    ]
    buf = io.BytesIO()
    buf.write((",".join(table.column_names) + "\n").encode("utf-8"))
    if table.num_rows:
        pacsv.write_csv(pa.table(dict(zip(table.column_names, cols, strict=True))), buf, WRITE)
    return buf.getvalue()


def gzip_bytes(data: bytes) -> bytes:
    """Gzip with a fixed level, no file name and no time: the same data gives the same bytes."""
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=GZIP_LEVEL, mtime=0) as g:
        g.write(data)
    return buf.getvalue()


def parquet_bytes(table: pa.Table) -> bytes:
    buf = io.BytesIO()
    pq.write_table(table, buf, compression="zstd")
    return buf.getvalue()


# -- the public tables ------------------------------------------------------------------------


def hidden_names(user_names: Path, hidden: Path) -> dict[str, frozenset[str]]:
    """Per wiki host, the normalized names of namespaces 2 to 5 (canonical ones added)."""
    raw: dict[str, set[str]] = {}
    if user_names.exists():
        for h, names in json.loads(user_names.read_text("utf-8"))["user_namespaces"].items():
            raw.setdefault(h, set()).update(names)
    if hidden.exists():
        for h, by_ns in json.loads(hidden.read_text("utf-8"))["namespaces"].items():
            for names in by_ns.values():
                raw.setdefault(h, set()).update(names)
    out = privacy.names_by_host(raw)
    extra = frozenset({"project", "project talk"})
    return {h: v | extra for h, v in out.items()}


def hidden_target(url: str, names: dict[str, frozenset[str]]) -> bool:
    """The tagged URL points at a page in namespaces 2 to 5; an unknown wiki's prefixed page
    counts as one (the check fails closed)."""
    try:
        return privacy.is_user_page_url(url, names)
    except privacy.UnknownNamespaces:
        return True


def _to_day(col: pa.ChunkedArray) -> pa.ChunkedArray:
    return pc.cast(col, pa.date32())


def public_table(
    name: str, table: pa.Table, names: dict[str, frozenset[str]]
) -> tuple[pa.Table, Counter]:
    """The public form of a table, and what was counted instead of listed."""
    hidden: Counter = Counter()
    if name in LINK_TABLES:
        ns = table["namespace"].to_pylist()
        urls = table["url"].to_pylist()
        keep = []
        for n, u in zip(ns, urls, strict=True):
            if n in HIDDEN_NAMESPACES:
                hidden[f"namespace_{n}"] += 1
                keep.append(False)
            elif hidden_target(u, names) or privacy.REDACTED in u:
                hidden["url_to_hidden_page"] += 1
                keep.append(False)
            else:
                keep.append(True)
        table = table.filter(pa.array(keep))
    if name == "links":
        table = table.drop_columns(["added_rev_id", "removed_rev_id"])
        table = table.set_column(
            table.schema.get_field_index("added_at"), "added_on", _to_day(table["added_at"])
        )
        table = table.set_column(
            table.schema.get_field_index("removed_at"), "removed_on", _to_day(table["removed_at"])
        )
        table = table.sort_by(
            [("wiki", "ascending"), ("page_id", "ascending"), ("url", "ascending")]
        )
    elif name == "link_snapshots":
        table = table.sort_by(
            [
                ("snapshot", "ascending"),
                ("wiki", "ascending"),
                ("page_id", "ascending"),
                ("url", "ascending"),
            ]
        )
    elif name == "enwiki_filter_additions":
        table = table.drop_columns(["rev_id", "removed_rev_id"])
        table = table.set_column(
            table.schema.get_field_index("timestamp"), "added_on", _to_day(table["timestamp"])
        )
        table = table.set_column(
            table.schema.get_field_index("removed_at"), "removed_on", _to_day(table["removed_at"])
        )
        table = table.sort_by(
            [("added_on", "ascending"), ("page_id", "ascending"), ("url", "ascending")]
        )
    elif name == "edition_rules":
        table = table.set_column(
            table.schema.get_field_index("last_edit"), "last_edit_on", _to_day(table["last_edit"])
        )
    elif name == "counts":
        table = table.sort_by(
            [
                ("snapshot", "ascending"),
                ("wiki", "ascending"),
                ("tag", "ascending"),
                ("namespace", "ascending"),
            ]
        )
    return table, hidden


def table_problems(name: str, table: pa.Table) -> list[str]:
    """Release rules on one public table."""
    out = []
    for f in table.schema:
        if f.name.lower() in FORBIDDEN_COLUMNS or PERSON_NAME.search(f.name):
            out.append(f"{name}: column {f.name} could hold a person")
        if name in LINK_TABLES:
            if REV_NAME.search(f.name):
                out.append(f"{name}: column {f.name} holds a revision id")
            if pa.types.is_timestamp(f.type) or pa.types.is_time(f.type):
                out.append(f"{name}: column {f.name} holds a time finer than a day")
            if pa.types.is_string(f.type) and f.name not in ("url", "title"):
                vals = [v for v in table[f.name].to_pylist()[:5000] if v]
                if any(TIME_TEXT.match(v) for v in vals):
                    out.append(f"{name}: column {f.name} holds times finer than a day as text")
    if name in LINK_TABLES and table.num_rows:
        bad = sum(n in HIDDEN_NAMESPACES for n in table["namespace"].to_pylist())
        if bad:
            out.append(f"{name}: {bad} rows in namespaces 2 to 5")
        red = sum(privacy.REDACTED in u for u in table["url"].to_pylist())
        if red:
            out.append(f"{name}: {red} redacted URLs listed")
    return out


# -- the pack ---------------------------------------------------------------------------------


def start_table(links: pa.Table) -> pa.Table:
    """The links table for articles, whole, with the article's address first after the id."""
    t = links.filter(pc.equal(links["namespace"], 0)).drop_columns(["namespace"])
    hosts = [
        f"https://{w[:-4].replace('_', '-')}.wikipedia.org/wiki/" for w in t["wiki"].to_pylist()
    ]
    addr = [h + ti.replace(" ", "_") for h, ti in zip(hosts, t["title"].to_pylist(), strict=True)]
    return t.add_column(t.schema.get_field_index("title") + 1, "article_url", pa.array(addr))


def _fixed_zip(data: bytes, when: date) -> bytes:
    """The workbook's bytes with fixed entry times and document dates."""
    stamp = f"{when.isoformat()}T00:00:00Z"
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            body = src.read(info.filename)
            if info.filename == "docProps/core.xml":
                body = re.sub(
                    rb"(<dcterms:(created|modified)[^>]*>)[^<]*(</dcterms:\2>)",
                    lambda m: m.group(1) + stamp.encode() + m.group(3),
                    body,
                )
            fixed = zipfile.ZipInfo(info.filename, date_time=(1980, 1, 1, 0, 0, 0))
            fixed.compress_type = zipfile.ZIP_DEFLATED
            fixed.external_attr = info.external_attr
            dst.writestr(fixed, body, compresslevel=9)
    return out.getvalue()


def workbook_bytes(start: pa.Table, readme: list[str], when: date) -> bytes:
    """Read me, Start here and Fields, with fixed times."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font

    wb = Workbook(write_only=True)
    bold = Font(bold=True)
    s = wb.create_sheet("Read me")
    s.column_dimensions["A"].width = 110
    first = WriteOnlyCell(s, value=readme[0])
    first.font = Font(bold=True, size=13)
    s.append([first])
    for line in readme[1:]:
        s.append([line])

    def sheet(title: str, header: list[str], rows: Any) -> None:
        sh = wb.create_sheet(title)
        sh.freeze_panes = "A2"
        cells = []
        for h in header:
            c = WriteOnlyCell(sh, value=h)
            c.font = bold
            cells.append(c)
        sh.append(cells)
        for r in rows:
            sh.append(r)

    names = start.column_names

    def plain(v: Any) -> Any:
        return int(v) if isinstance(v, bool) else v

    sheet("Start here", names, ([plain(r[c]) for c in names] for r in start.to_pylist()))
    sheet("Fields", ["table", "column", "type", "meaning", "allowed_values"], fields_rows())
    wb.properties.creator = "ChatTagCite"
    buf = io.BytesIO()
    wb.save(buf)
    return _fixed_zip(buf.getvalue(), when)


def type_words(t: pa.DataType) -> str:
    if pa.types.is_boolean(t):
        return "1 or 0"
    if pa.types.is_integer(t):
        return "integer"
    if pa.types.is_date(t):
        return "date"
    return "string"


_TYPES: dict[tuple[str, str], str] = {}


def fields_rows() -> list[list[str]]:
    return [[t, c, _TYPES.get((t, c), ""), m, a] for t, c, m, a in FIELDS]


def fields_bytes() -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["table", "column", "type", "meaning", "allowed_values"])
    w.writerows(fields_rows())
    return buf.getvalue().encode("utf-8")


def codebook_bytes() -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["column", "value", "meaning"])
    for col, values in CODES.items():
        for v, m in values.items():
            w.writerow([col, v, m])
    return buf.getvalue().encode("utf-8")


def licenses_text() -> str:
    return f"""# Licenses

## The data
Every table, the start-here files, `fields.csv`, `codebook.csv` and the cover are dedicated to
the public domain under **CC0 1.0** (https://creativecommons.org/publicdomain/zero/1.0/).

They hold facts extracted by rule from Wikimedia's public data: the monthly dumps of each
edition's `externallinks` and `page` tables, the English `change_tag` table, the public log of
English edit filter 1346, the Action API (page ids, titles, revisions read in memory, edit
filters) and the Analytics API (page views, CC0 1.0). No page text is in this dataset: the dumps'
text is licensed under CC BY-SA 4.0 and GFDL, and only URLs, ids, titles, namespaces, dates,
types and counts are kept.

## The cover
Drawn by code from this dataset's own links. Its type is Inter 4.1 by Rasmus Andersson, under
the SIL Open Font License 1.1 (https://github.com/rsms/inter).

{TRACE}

Wikipedia and Wikimedia are trademarks of the Wikimedia Foundation. ChatTagCite is an
independent project and is not endorsed by or affiliated with the Wikimedia Foundation.
"""


def dataset_citation(version: str, released: str, doi: str | None, repo_public: bool) -> str:
    lines = [
        "cff-version: 1.2.0",
        'message: "If you use this dataset, please cite it as below."',
        "type: dataset",
        'title: "ChatTagCite: Wikipedia citations whose links carry a chatbot\'s tracking tag"',
        f'version: "{version}"',
        f'date-released: "{released}"',
        "authors:",
        "  - family-names: Kraishan",
        "    given-names: Obada",
        '    affiliation: "College of Media and Communication, Texas Tech University"',
        f'    orcid: "https://orcid.org/{ORCID}"',
        "license: CC0-1.0",
        f'url: "{HF_URL}"',
    ]
    if repo_public:
        lines += [
            f'repository-code: "{REPO_URL}"',
            "identifiers:",
            "  - type: doi",
            f"    value: {ZENODO_CONCEPT_DOI}",
            '    description: "The code and documents that build the dataset, on Zenodo (all versions)"',
        ]
    if doi:
        lines.append(f'doi: "{doi}"')
    lines += [
        "keywords:",
        "  - Wikipedia",
        "  - citations",
        "  - chatbots",
        "  - link tracking",
        "  - computational social science",
    ]
    return "\n".join(lines) + "\n"


class Writer:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.files: list[dict[str, Any]] = []

    def put(
        self,
        rel: str,
        data: bytes,
        table: str | None = None,
        rows: int | None = None,
        content: bytes | None = None,
    ) -> None:
        path = self.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        entry: dict[str, Any] = {
            "path": rel,
            "bytes": len(data),
            "sha256": sha256(path),
            "table": table,
            "rows": rows,
        }
        if content is not None:
            entry["content_sha256"] = hashlib.sha256(content).hexdigest()
        self.files.append(entry)


def build(
    tables_dir: Path,
    out: Path,
    version: str,
    facts: dict[str, Any],
    names: dict[str, frozenset[str]],
    cover: Path | None,
    when: date,
    draft: bool = True,
    repo_public: bool = False,
    doi: str | None = None,
    run: str = "",
) -> dict[str, Any]:
    """Write the pack into ``out`` (which must not exist) and return its manifest. ``run`` is
    the monthly run it is built for; it is kept in the facts beside the pack, not in the pack."""
    if out.exists():
        raise FileExistsError(f"{out} exists; a pack is built once. Move it aside first.")
    out.mkdir(parents=True)
    w = Writer(out)
    rows: dict[str, int] = {}
    hidden: dict[str, dict[str, int]] = {}
    public: dict[str, pa.Table] = {}
    for name in TABLES:
        t, h = public_table(name, pq.read_table(tables_dir / f"{name}.parquet"), names)
        problems = table_problems(name, t)
        if problems:
            raise ReleaseError("; ".join(problems))
        for f in t.schema:
            _TYPES[(name, f.name)] = type_words(f.type)
        text = csv_bytes(t)
        w.put(f"data/{name}.parquet", parquet_bytes(t), name, t.num_rows, text)
        w.put(f"csv/{name}.csv.gz", gzip_bytes(text), name, t.num_rows, text)
        rows[name] = t.num_rows
        hidden[name] = dict(sorted(h.items()))
        public[name] = t
    start = start_table(public["links"])
    for f in start.schema:
        _TYPES[("00_start_here", f.name)] = type_words(f.type)
    start_text = csv_bytes(start)
    w.put(START_CSV, start_text, "00_start_here", start.num_rows, start_text)
    facts = {
        **facts,
        "rows": rows,
        "hidden": hidden,
        "version": version,
        "start_rows": start.num_rows,
        "draft": draft,
        "repo_public": repo_public,
        "doi": doi,
        "built_on": when.isoformat(),
        **({"run": run} if run else {}),
    }
    w.put(START_XLSX, workbook_bytes(start, readme_lines(facts), when))
    w.put(FIELDS_CSV, fields_bytes())
    w.put(CODEBOOK_CSV, codebook_bytes())
    w.put("LICENSES.md", licenses_text().encode("utf-8"))
    w.put("CITATION.cff", dataset_citation(version, when.isoformat(), doi, repo_public).encode())
    if cover is not None:
        w.put(COVER, cover.read_bytes())
    manifest = {
        "dataset": DATASET,
        "version": version,
        "built": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "code": {"package": "chattagcite", "version": __version__},
        "license": CC0,
        "rows": rows,
        "counted_not_listed": hidden,
        "files": sorted(w.files, key=lambda f: f["path"]),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    facts_path(out).write_text(json.dumps(facts, indent=1, default=str) + "\n", "utf-8")
    write_card(out, facts)
    return manifest


def facts_path(pack: Path) -> Path:
    """The card's facts, kept beside the pack (not in it: they are not a release file)."""
    return pack.parent / f"{pack.name}.facts.json"


def other_run(pack: Path, run: str) -> str:
    """Why this pack, built already, is not the one of the month ``run``, or "". A version closed
    without a merge leaves its pack under the name the next month's version takes: it must never
    be sent as that month's. A pack whose facts name no run (0.1.0) is not judged here."""
    from chattagcite import monthly

    built_for = json.loads(facts_path(pack).read_text(encoding="utf-8")).get("run")
    if not run or not built_for or built_for == run:
        return ""
    why = f"the pack of {pack.name} was built for the run {built_for}, not for {run}. "
    e = monthly.last_entry(pack.name, pack.parent / monthly.DELIVERIES.name)
    if e and e.get("state") == monthly.DRAFT:
        return (
            f"{why}Its pull request #{e['pr']} was not merged: take it back with "
            f"{monthly.withdraw_words(pack.name, e['pr'])}"
        )
    return (
        f"{why}The record holds no draft of it to withdraw: move {pack.name}, "
        f"{facts_path(pack).name} and, if they are there, {pack.name}.usage.json and "
        f"{pack.name}-kaggle from {pack.parent} into {pack.parent / 'superseded'} by hand."
    )


def write_card(pack: Path, facts: dict[str, Any]) -> str:
    """The card (``README.md``), from the pack's facts; the manifest does not list it, so a
    card can be rewritten (DRAFT off, a DOI added) without changing any data file."""
    from chattagcite.card import card_text

    m = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
    sizes = {f["path"]: f["bytes"] for f in m["files"]}
    text = card_text({**facts, "sizes": sizes})
    (pack / "README.md").write_text(text, encoding="utf-8")
    return text


def readme_lines(f: dict[str, Any]) -> list[str]:
    return [
        f"ChatTagCite {f['version']}: Wikipedia citations whose links carry a chatbot's tag",
        "",
        TRACE,
        "",
        "Start here: one row per tagged link in an article (namespace 0), in every Wikipedia "
        "edition the monthly dumps cover, with when it was first and last seen, when it was "
        "added and removed (UTC days), how it was removed, and the article's views meanwhile.",
        f"Rows: {f['start_rows']:,}. The other tables and every column are described on the "
        "Fields sheet and in the dataset's card.",
        "",
        "Removal types (removal_type):",
        *[f"  {k}: {v}" for k, v in REMOVAL_TYPES.items()],
        "",
        "removed_by_bot: whether the account that made the removing edit is in a bot group "
        "(yes, no or unknown, written as words); only the answer is kept, never the account.",
        "",
        "Other yes and no columns are 1 and 0; dates are YYYY-MM-DD (UTC days); an empty cell "
        "has no value.",
        "No language model produced any value: every value is extracted by rule from "
        "Wikimedia's public data.",
        "No person is in this dataset: no username, user id or IP address, and no page in the "
        "user or project namespaces is listed (they are counted).",
        f"License: CC0 1.0. Source: {HF_URL}",
    ]


# -- the check --------------------------------------------------------------------------------


def png_size(path: Path) -> tuple[int, int]:
    import struct

    with path.open("rb") as fh:
        head = fh.read(24)
    return struct.unpack(">II", head[16:24])


def card_problems(card: str, draft: bool) -> list[str]:
    out = []
    if TRACE not in card:
        out.append("the card lacks the tag-is-a-trace line")
    if STRIPPED not in card:
        out.append("the card lacks the tag_stripped wording")
    if draft and "DRAFT" not in card:
        out.append("the card is not marked DRAFT")
    if not draft and "DRAFT" in card:
        out.append("the card is still marked DRAFT")
    heads = re.findall(r"^## (.+)$", card, flags=re.M)
    if not heads or heads[0] != CARD_HEADINGS[0]:
        out.append("'Start here' is not the card's first section")
    missing = [h for h in CARD_HEADINGS if h not in heads]
    if missing:
        out.append(f"the card lacks sections: {missing}")
    if "no language model" not in card.lower():
        out.append("the card does not say that no model produced any value")
    return out


def check(pack: Path, draft: bool = True) -> list[str]:
    """Every release rule; an empty list means the pack passes."""
    problems: list[str] = []
    m = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
    listed = {f["path"] for f in m["files"]}
    for f in m["files"]:
        p = pack / f["path"]
        if not p.exists():
            problems.append(f"{f['path']} is missing")
            continue
        if p.stat().st_size != f["bytes"] or sha256(p) != f["sha256"]:
            problems.append(f"{f['path']} does not match the manifest")
    for name in TABLES:
        rel = f"data/{name}.parquet"
        if rel not in listed:
            problems.append(f"{rel} is not in the pack")
            continue
        t = pq.read_table(pack / rel)
        problems += table_problems(name, t)
        text = csv_bytes(t)
        gz = pack / f"csv/{name}.csv.gz"
        if not gz.exists() or gzip.decompress(gz.read_bytes()) != text:
            problems.append(f"csv/{name}.csv.gz does not match data/{name}.parquet")
        if name == "links":
            start = start_table(t)
            if (pack / START_CSV).read_bytes() != csv_bytes(start):
                problems.append(f"{START_CSV} does not match the links table")
    for rel in (START_XLSX, FIELDS_CSV, CODEBOOK_CSV, "LICENSES.md", "CITATION.cff"):
        if rel not in listed:
            problems.append(f"{rel} is not in the pack")
    if (pack / START_XLSX).exists():
        from openpyxl import load_workbook

        sheets = load_workbook(pack / START_XLSX, read_only=True).sheetnames
        if sheets != ["Read me", "Start here", "Fields"]:
            problems.append(f"{START_XLSX} has sheets {sheets}")
    if (pack / COVER).exists() and png_size(pack / COVER) != COVER_SIZE:
        problems.append(f"{COVER} is not {COVER_SIZE[0]} by {COVER_SIZE[1]}")
    card = (pack / "README.md").read_text(encoding="utf-8") if (pack / "README.md").exists() else ""
    problems += card_problems(card, draft) if card else ["README.md (the card) is missing"]
    for name in TABLES:
        if f"config_name: {name}" not in card:
            problems.append(f"the card has no configuration for {name}")
    return problems


# -- Kaggle -----------------------------------------------------------------------------------

KAGGLE_METADATA = "dataset-metadata.json"


def kaggle(pack: Path, folder: Path, private: bool = True) -> list[str]:
    """The Kaggle folder: one plain CSV per table, the start-here files first, the field list,
    the codebook and the licenses; no README.md and no cover. Returns the file names."""
    if folder.exists():
        raise FileExistsError(f"{folder} exists; move it aside first")
    folder.mkdir(parents=True)
    names = [START_CSV, START_XLSX]
    for n in names:
        shutil.copyfile(pack / n, folder / n)
    for name in TABLES:
        (folder / f"{name}.csv").write_bytes(
            gzip.decompress((pack / f"csv/{name}.csv.gz").read_bytes())
        )
        names.append(f"{name}.csv")
    for n in (FIELDS_CSV, CODEBOOK_CSV, "LICENSES.md"):
        shutil.copyfile(pack / n, folder / n)
        names.append(n)
    facts = json.loads(facts_path(pack).read_text(encoding="utf-8"))
    meta = kaggle_metadata(facts, private)
    (folder / KAGGLE_METADATA).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return names


def kaggle_metadata(facts: dict[str, Any], private: bool) -> dict[str, Any]:
    by_table: dict[str, list[dict[str, str]]] = {}
    for t, c, meaning, _ in FIELDS:
        by_table.setdefault(t, []).append({"name": c, "description": meaning})
    resources = [
        {
            "path": START_CSV,
            "description": "Start here: the links table for articles, "
            "whole, with the article's address.",
        }
    ]
    for t in TABLES:
        resources.append(
            {
                "path": f"{t}.csv",
                "description": f"The {t} table.",
                "schema": {"fields": by_table.get(t, [])},
            }
        )
    return {
        "title": "ChatTagCite: chatbot-tagged links in Wikipedia",
        "description": kaggle_description(facts),
        "id": f"{KAGGLE_OWNER}/chattagcite",
        "subtitle": "Wikipedia citations whose links carry a chatbot's tracking tag",
        "licenses": [{"name": "CC0-1.0"}],
        "isPrivate": private,
        "keywords": ["internet", "tabular", "text", "social science"],
        "resources": resources,
    }


def kaggle_description(f: dict[str, Any]) -> str:
    """The Kaggle page's description: each paragraph and list item on one line (Kaggle shows a
    single newline as a line break). The code repository is named only once it is public."""
    rows = f.get("rows", {})
    hidden = sum(sum(v.values()) for v in f.get("hidden", {}).values())
    lines = [
        "Wikipedia citations whose links carry a chatbot's tracking tag (utm_source=chatgpt.com, "
        "utm_source=openai, utm_source=copilot.com and a few probes), in every Wikipedia edition "
        f"the monthly dumps cover, from {f.get('first_snapshot')} to {f.get('last_snapshot')}: "
        "when each link appeared, when and how it was removed, the site it points to, and how "
        "many people read the article meanwhile.",
        "",
        f"**{TRACE}**",
        "",
        "## Start here",
        f"- **00_start_here.csv** ({f.get('start_rows', 0):,} rows): one row per tagged link in "
        "an article, with the article's address, the UTC days it was added and removed, how it "
        "was removed, and the article's views while it was there. 00_start_here.xlsx holds the "
        "same rows with a Read me sheet and a Fields sheet.",
        "- **fields.csv** says what every column means; **codebook.csv** says what every code "
        "means (removal types, tags, statuses, namespaces).",
        "",
        "## The tables",
        f"- links.csv ({rows.get('links', 0):,} rows): one row per tagged link over its life.",
        f"- link_snapshots.csv ({rows.get('link_snapshots', 0):,} rows): one row per tagged link "
        "per monthly dump.",
        f"- counts.csv ({rows.get('counts', 0):,} rows): tagged links by edition, dump, tag and "
        "namespace (user and project pages are counted here only).",
        f"- enwiki_filter_additions.csv ({rows.get('enwiki_filter_additions', 0):,} rows): English "
        "links that edit filter 1346 saw added, including those removed before any monthly dump.",
        "- regimes.csv and edition_rules.csv: how each chatbot tags its links, and the edit filters "
        "that mark them.",
        "",
        "## Read with care",
        "- No table holds a revision id or a time finer than a day.",
        f"- Links on user and project pages, and links that point at them, are counted, never "
        f"listed ({hidden:,} rows left out of the listing tables in this version).",
        f"- A stripped tag (removal_type tag_stripped): {STRIPPED}",
        "- No language model produced any value: every value is extracted by rule from "
        "Wikimedia's public data.",
        "",
        f"The full data card, the method and the Parquet files are on Hugging Face: {HF_URL}",
        *(
            [
                "",
                f"The code that builds it: {REPO_URL} (Apache-2.0). Its code and documents are "
                f"archived on Zenodo: https://doi.org/{ZENODO_CONCEPT_DOI} (all versions).",
            ]
            if f.get("repo_public")
            else []
        ),
        "",
        "License: CC0 1.0. Wikipedia and Wikimedia are trademarks of the Wikimedia Foundation; "
        "ChatTagCite is independent of it.",
    ]
    return "\n".join(lines)


def kaggle_check(folder: Path) -> list[str]:
    problems = []
    files = sorted(p.name for p in folder.iterdir())
    if "README.md" in files:
        problems.append("the Kaggle folder holds a README.md")
    if any(f.lower().endswith((".png", ".jpg", ".jpeg")) for f in files):
        problems.append("the Kaggle folder holds a cover image")
    meta = json.loads((folder / KAGGLE_METADATA).read_text(encoding="utf-8"))
    if "image" in meta:
        problems.append("dataset-metadata.json has an image key")
    for t in TABLES:
        if f"{t}.csv" not in files:
            problems.append(f"the Kaggle folder lacks {t}.csv")
    if sorted(files)[0] != START_CSV:
        problems.append("the start-here file does not come first")
    return problems


# -- command line -----------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    from chattagcite import card

    ap = argparse.ArgumentParser(description="Build and check a release pack (no upload).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--version", required=True)
    b.add_argument("--tables", type=Path, default=Path("data/interim/tables"))
    b.add_argument("--out", type=Path, default=Path("data/release"))
    b.add_argument("--final", action="store_true", help="no DRAFT mark")
    b.add_argument("--repo-public", action="store_true")
    b.add_argument("--doi")
    b.add_argument(
        "--run",
        default="",
        help="the monthly run it is built for, YYYYMMDD: kept in its facts, and a pack built "
        "already for another run is refused",
    )
    c = sub.add_parser("check")
    c.add_argument("--version", required=True)
    c.add_argument("--out", type=Path, default=Path("data/release"))
    c.add_argument("--final", action="store_true")
    k = sub.add_parser("kaggle")
    k.add_argument("--version", required=True)
    k.add_argument("--out", type=Path, default=Path("data/release"))
    rc = sub.add_parser("card", help="rewrite a pack's card from its facts")
    rc.add_argument("--version", required=True)
    rc.add_argument("--out", type=Path, default=Path("data/release"))
    rc.add_argument("--final", action="store_true")
    rc.add_argument("--repo-public", action="store_true")
    rc.add_argument("--doi")
    args = ap.parse_args(argv)
    pack = args.out / args.version
    if args.cmd == "build" and pack.exists() and facts_path(pack).exists():
        # built already (a job stopped after the build and before it was recorded): check it,
        # unless it is another month's
        why = other_run(pack, args.run)
        if why:
            print(f"PROBLEM {why}")
            return 1
        print(f"{pack.name} is built already: checking it")
        args.cmd = "check"
    if args.cmd == "build":
        facts = card.gather_facts()
        names = hidden_names(
            Path("data/interim/siteinfo/user_namespaces.json"),
            Path("data/interim/siteinfo/hidden_namespaces.json"),
        )
        cover = Path("data/interim/cover") / COVER
        # built under a temporary name and renamed once whole: a stopped build is moved aside
        # and built again
        part = args.out / f"{args.version}.part"
        if part.exists():
            aside = (
                args.out / "superseded" / f"{part.name}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
            )
            aside.parent.mkdir(parents=True, exist_ok=True)
            part.rename(aside)
            if facts_path(part).exists():
                facts_path(part).rename(aside.parent / facts_path(aside).name)
        if pack.exists():
            raise FileExistsError(f"{pack} exists without its facts; move it aside first.")
        m = build(
            args.tables,
            part,
            args.version,
            facts,
            names,
            cover if cover.exists() else None,
            datetime.now(timezone.utc).date(),  # dates are UTC days
            draft=not args.final,
            repo_public=args.repo_public,
            doi=args.doi,
            run=args.run,
        )
        facts_path(part).rename(facts_path(pack))
        part.rename(pack)
        print(
            json.dumps(
                {
                    "rows": m["rows"],
                    "counted_not_listed": m["counted_not_listed"],
                    "files": len(m["files"]),
                },
                indent=1,
            )
        )
        problems = check(pack, draft=not args.final)
    elif args.cmd == "check":
        problems = check(pack, draft=not args.final)
    elif args.cmd == "card":
        facts = json.loads(facts_path(pack).read_text(encoding="utf-8"))
        facts.update(draft=not args.final, repo_public=args.repo_public, doi=args.doi)
        facts_path(pack).write_text(json.dumps(facts, indent=1, default=str) + "\n", "utf-8")
        write_card(pack, facts)
        problems = check(pack, draft=not args.final)
    else:
        folder = args.out / f"{args.version}-kaggle"
        print(json.dumps(kaggle(pack, folder), indent=1))
        problems = kaggle_check(folder)
    for p in problems:
        print(f"PROBLEM {p}")
    print("checks: all passed" if not problems else f"checks: {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
