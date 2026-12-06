"""Build, validate and write ChatTagCite's tables.

    python -m chattagcite.tables build --raw data/raw/backfill --pages data/interim/pages
        --filter data/interim/filter1346 --out data/interim/tables

The builders read the raw backfill (one Parquet file per edition and run), the page lookups
(current namespace and title of each page id) and the filter-1346 results. Every table is
validated row by row against its model in ``models`` and checked for duplicate keys before it
is written. Rows on user pages (namespaces 2 and 3) are counted in ``counts`` and never listed.
"""

from __future__ import annotations

import argparse
import json
import sys
import types
import typing
from collections import defaultdict
from collections.abc import Iterable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from chattagcite import models, privacy
from chattagcite.backfill import read_manifest

#: The user-namespace names of the wikis that tagged URLs point at (from each wiki's siteinfo).
NAMES_FILE = Path("data/interim/siteinfo/user_namespaces.json")
#: The history batch's results (one line per page), the daily page views per article, and the
#: rules of the editions.
HISTORY_FILE = Path("data/interim/history/results.jsonl")
VIEWS_FILE = Path("data/interim/pageviews/series.jsonl")
RULES_FILE = Path("data/interim/s3/edition_rules.jsonl")
MARKS_FILE = Path("data/interim/history/bot_marks.jsonl")
#: The tables whose ``url`` is a tagged link (checked for user pages).
LINK_TABLES = frozenset({"link_snapshots", "links", "enwiki_filter_additions"})

# -- validation and writing -----------------------------------------------------------------


class TableError(ValueError):
    """A table failed its checks."""


def validate(
    name: str,
    rows: Iterable[dict[str, Any]],
    names: dict[str, frozenset[str]] | None = None,
) -> list[models.Row]:
    """Every row through its model, then the key and column checks; the rows as models.

    With ``names`` (user-namespace names by wiki host), a row whose URL points at a user page
    is refused, and so is a URL to a wiki whose user-namespace names are not known.
    """
    model = models.TABLES[name]
    bad = models.FORBIDDEN_COLUMNS & set(model.model_fields)
    if bad:  # pragma: no cover - a guard on the models themselves
        raise TableError(f"{name} has columns that would hold a person: {sorted(bad)}")
    out = []
    for i, row in enumerate(rows):
        try:
            out.append(model(**row))
        except Exception as exc:
            raise TableError(f"{name} row {i}: {exc}") from exc
    if names is not None and name in LINK_TABLES:
        for i, obj in enumerate(out):
            url = obj.url  # type: ignore[attr-defined]
            try:
                user = privacy.is_user_page_url(url, names)
            except privacy.UnknownNamespaces as exc:
                raise TableError(f"{name} row {i}: user-namespace names unknown for {exc}") from exc
            if user:
                raise TableError(f"{name} row {i}: the URL points at a user page")
    key = models.KEYS[name]
    seen: set[tuple] = set()
    for obj in out:
        k = tuple(getattr(obj, f) for f in key)
        if k in seen:
            raise TableError(f"{name}: duplicate key {k}")
        seen.add(k)
    return out


def _arrow_type(annotation: Any) -> Any:
    import pyarrow as pa

    args = typing.get_args(annotation)
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        inner = [a for a in args if a is not type(None)]
        return _arrow_type(inner[0])
    if origin is typing.Literal:
        return pa.string()
    simple = {
        int: pa.int64(),
        str: pa.string(),
        bool: pa.bool_(),
        float: pa.float64(),
        date: pa.date32(),
        datetime: pa.timestamp("ms", tz="UTC"),
    }
    return simple[annotation]


def arrow_schema(name: str) -> Any:
    import pyarrow as pa

    model = models.TABLES[name]
    hints = typing.get_type_hints(model)
    return pa.schema([(f, _arrow_type(hints[f])) for f in model.model_fields])


def write(name: str, rows: list[models.Row], out_dir: Path) -> Path:
    """Write validated rows to ``out_dir/<name>.parquet`` (replacing a derived file)."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    out_dir.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist([r.model_dump() for r in rows], schema=arrow_schema(name))
    path = out_dir / f"{name}.parquet"
    pq.write_table(table, path, compression="zstd")
    return path


def read(path: Path) -> list[dict[str, Any]]:
    import pyarrow.parquet as pq

    return pq.read_table(path).to_pylist()


# -- the regimes ------------------------------------------------------------------------------

REGIMES: list[dict[str, Any]] = [
    {
        "regime_id": "chatgpt_search_2024_10",
        "chatbot": "ChatGPT",
        "tag": "chatgpt",
        "start": date(2024, 10, 31),
        "end": None,
        "change": "ChatGPT search launches: answers with links to web sources, the links that "
        "carry utm_source=chatgpt.com. Taken as the start of the chatgpt tag.",
        "source_url": "https://openai.com/index/introducing-chatgpt-search/",
        "source_title": "OpenAI, Introducing ChatGPT search (31 Oct 2024)",
        "source_kind": "primary",
        "note": "The announcement dates the search feature and its links; it does not mention "
        "the tag. An adding date before it is flagged as an error to look into.",
    },
    {
        "regime_id": "openai_api_tags_2025_03",
        "chatbot": "ChatGPT (OpenAI API)",
        "tag": "chatgpt",
        "start": date(2025, 3, 11),
        "end": None,
        "change": "The developer API's web_search tool returns url_citation links that carry "
        "utm_source=chatgpt.com, so a tagged link may come from any product built on the API.",
        "source_url": "https://developers.openai.com/cookbook/examples/responses_api/"
        "responses_example",
        "source_title": "OpenAI Cookbook, Web Search and States with Responses API (11 Mar 2025)",
        "source_kind": "primary",
        "note": "The start is the date of the example, not of the feature, which may be older.",
    },
    {
        "regime_id": "chatgpt_more_links_2025_06",
        "chatbot": "ChatGPT",
        "tag": "chatgpt",
        "start": date(2025, 6, 16),
        "end": None,
        "change": "Links under ChatGPT's 'more' section start carrying the tag as well.",
        "source_url": "https://www.seroundtable.com/openai-chatgpt-analytics-update-39590.html",
        "source_title": "Search Engine Roundtable, 16 Jun 2025",
        "source_kind": "secondary",
        "note": "Reported date; no vendor source.",
    },
    {
        "regime_id": "chatgpt_gap_2026_10",
        "chatbot": "ChatGPT",
        "tag": "chatgpt",
        "start": date(2026, 10, 9),
        "end": date(2026, 10, 15),
        "change": "Links in ChatGPT's answers lost the tag for some days; it came back, "
        "reported as a bug.",
        "source_url": "https://www.seroundtable.com/utm-parameters-missing-chatgpt-42299.html",
        "source_title": "Search Engine Roundtable, 14 Oct 2026 (updated 15 Oct)",
        "source_kind": "secondary",
        "note": "The start day comes from the reports' quotes, not from OpenAI; approximate.",
    },
    {
        "regime_id": "gemini_tags_start_2026_09",
        "chatbot": "Google Gemini",
        "tag": "gemini",
        "start": date(2026, 9, 1),
        "end": None,
        "change": "Gemini starts adding utm_source=gemini to cited links.",
        "source_url": "https://www.searchenginejournal.com/google-gemini-adds-utm-parameters-"
        "for-referral-attribution/591754/",
        "source_title": "Search Engine Journal, 1 Oct 2026",
        "source_kind": "secondary",
        "note": "'Early September': the day is approximate. No Google documentation found.",
    },
    {
        "regime_id": "gemini_tags_end_2026_09",
        "chatbot": "Google Gemini",
        "tag": "gemini",
        "start": None,
        "end": date(2026, 9, 28),
        "change": "Gemini stops adding the tag, around 28 September 2026.",
        "source_url": "https://www.seroundtable.com/gemini-utm-parameters-42399.html",
        "source_title": "Search Engine Roundtable, 30 Oct 2026",
        "source_kind": "secondary",
        "note": "'Around September 28th': approximate.",
    },
]


#: A tag with no start in ``REGIMES`` is taken to exist from this day (an adding date before it
#: is flagged as an error to look into).
DEFAULT_TAG_START = date(2024, 1, 1)


def tag_starts(regimes: list[dict[str, Any]] = REGIMES) -> dict[str, date]:
    """Each tag's first day: the earliest start among its regimes."""
    out: dict[str, date] = {}
    for r in regimes:
        if r["start"] is not None:
            out[r["tag"]] = min(out.get(r["tag"], r["start"]), r["start"])
    return out


def added_before_tag(
    tag: str, added: datetime | None, starts: dict[str, date] | None = None
) -> bool | None:
    """Whether an adding date is before every one of its tags existed (None when undated)."""
    if added is None:
        return None
    starts = tag_starts() if starts is None else starts
    first = min(starts.get(t, DEFAULT_TAG_START) for t in tag.split("|"))
    return added.date() < first


# -- builders ---------------------------------------------------------------------------------


def run_date(run: str) -> date:
    return date(int(run[:4]), int(run[4:6]), int(run[6:8]))


def completed_at(text: str) -> datetime | None:
    if not text:
        return None
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def build_snapshots(raw: Path) -> list[dict[str, Any]]:
    """One row per edition and run streamed and checked."""
    out = []
    for manifest in sorted(raw.glob("*/manifest.jsonl")):
        latest: dict[str, dict] = {}
        for e in read_manifest(manifest):
            if e.get("status") == "ok":
                latest[e["wiki"]] = e
        for wiki, e in sorted(latest.items()):
            out.append(
                {
                    "snapshot": run_date(e["run"]),
                    "wiki": wiki,
                    "file_url": e["url"],
                    "file_bytes": e["bytes"],
                    "file_sha1": e["sha1"],
                    "sha1_ok": e["sha1_ok"],
                    "dump_completed_at": completed_at(e.get("dump_completed", "")),
                    "rows_total": e["rows_total"],
                    "rows_tagged": e["rows_tagged"],
                    "streamed_on": e["where"],
                }
            )
    return out


def raw_rows(raw: Path, snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every tagged row of every checked file."""
    import pyarrow.parquet as pq

    rows: list[dict[str, Any]] = []
    for s in snapshots:
        path = raw / s["snapshot"].strftime("%Y%m%d") / f"{s['wiki']}.parquet"
        rows.extend(pq.read_table(path).to_pylist())
    return rows


Pages = dict[tuple[str, int], dict[str, Any]]


def read_pages(folder: Path, dumps: Path | None = None) -> Pages:
    """(wiki, page_id) -> {"ns", "title", "missing"}: the API's latest answer, with pages that
    no longer exist filled from the ``page`` tables of the dumps where read (namespace, and the
    title in namespace 0 only: the dump's title has no namespace prefix)."""
    out: Pages = {}
    for f in sorted(folder.glob("*.jsonl")):
        for e in read_manifest(f):
            out[(e["wiki"], e["page_id"])] = e
    if dumps is not None and dumps.exists():
        import pyarrow.parquet as pq

        for f in sorted(dumps.glob("*/*.parquet")):
            wiki = f.stem
            for r in pq.read_table(f).to_pylist():
                cur = out.get((wiki, r["page_id"]))
                if cur is not None and cur.get("missing") and cur.get("ns") is None:
                    ns = r["namespace"]
                    out[(wiki, r["page_id"])] = {
                        **cur,
                        "ns": ns,
                        "title": r["title"] if ns == 0 else "",
                        "ns_from": "page_table",
                    }
    return out


def _exists(pages: Pages, wiki: str, page_id: int) -> bool:
    p = pages.get((wiki, page_id))
    return p is not None and not p.get("missing")


def _ns(pages: Pages, wiki: str, page_id: int) -> int | None:
    p = pages.get((wiki, page_id))
    return None if p is None else p.get("ns")


def _title(pages: Pages, wiki: str, page_id: int) -> str:
    p = pages.get((wiki, page_id))
    if p is None or p.get("ns") in models.USER_NAMESPACES:
        return ""
    return p.get("title") or ""


def build_link_snapshots(
    rows: list[dict[str, Any]],
    pages: Pages,
    names: dict[str, frozenset[str]] | None = None,
) -> list[dict[str, Any]]:
    """The rows outside the user namespaces, with namespace and title.

    A row whose namespace is unknown (a page that no longer exists and that no dump read lists)
    is counted, never listed: it might be a user page. So is a row whose URL points at a user
    page (its URL holds a username).
    """
    out = []
    for r in rows:
        ns = _ns(pages, r["wiki"], r["page_id"])
        if ns is None or ns in models.USER_NAMESPACES:
            continue
        if names is not None and privacy.is_user_page_url(r["url"], names):
            continue
        out.append(
            {
                "snapshot": run_date(r["run"]),
                "wiki": r["wiki"],
                "page_id": r["page_id"],
                "namespace": ns,
                "title": _title(pages, r["wiki"], r["page_id"]),
                "url": r["url"],
                "host": r["host"],
                "tag": r["tags"],
                "placement": r["placement"],
                "wrapper": r["wrapper"],
                "exact_case": r["exact_case"],
                "el_id": r["el_id"],
                "page_exists": _exists(pages, r["wiki"], r["page_id"]),
            }
        )
    return out


def build_links(
    link_snapshots: list[dict[str, Any]], snapshots: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """One row per (wiki, page, url): first and last snapshot, and whether still present."""
    runs: dict[str, list[date]] = defaultdict(list)
    for s in snapshots:
        runs[s["wiki"]].append(s["snapshot"])
    first_run = {w: min(v) for w, v in runs.items()}
    last_run = {w: max(v) for w, v in runs.items()}
    seen: dict[tuple[str, int, str], dict[str, Any]] = {}
    for r in sorted(link_snapshots, key=lambda x: x["snapshot"]):
        key = (r["wiki"], r["page_id"], r["url"])
        cur = seen.get(key)
        if cur is None:
            seen[key] = {
                "link_id": models.link_id(*key),
                "wiki": r["wiki"],
                "page_id": r["page_id"],
                "namespace": r["namespace"],
                "title": r["title"],
                "url": r["url"],
                "host": r["host"],
                "tag": r["tag"],
                "first_seen": r["snapshot"],
                "last_seen": r["snapshot"],
                "snapshots": 1,
                "page_exists": r["page_exists"],
            }
        else:
            cur["last_seen"] = r["snapshot"]
            cur["snapshots"] += 1
    out = []
    for link in seen.values():
        link["survived_to_first_snapshot"] = link["first_seen"] == first_run[link["wiki"]]
        link["status"] = "present" if link["last_seen"] == last_run[link["wiki"]] else "gone"
        out.append(link)
    return out


def build_counts(
    rows: list[dict[str, Any]], pages: Pages, snapshots: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Edition by snapshot by tag by namespace, user namespaces included (as counts)."""
    total = {(s["wiki"], s["snapshot"]): s["rows_total"] for s in snapshots}
    order: dict[str, list[date]] = defaultdict(list)
    for s in sorted(snapshots, key=lambda s: s["snapshot"]):
        order[s["wiki"]].append(s["snapshot"])
    links: dict[tuple, set] = defaultdict(set)
    for r in rows:
        ns = _ns(pages, r["wiki"], r["page_id"])
        for tag in r["tags"].split("|"):
            key = (run_date(r["run"]), r["wiki"], tag, ns)
            links[key].add((r["page_id"], r["url"], r["host"]))
    out = []
    for (snap, wiki, tag, ns), items in sorted(links.items(), key=lambda kv: str(kv[0])):
        runs = order[wiki]
        i = runs.index(snap)
        new = removed = None
        if i > 0:
            prev = links.get((runs[i - 1], wiki, tag, ns), set())
            now = {(p, u) for p, u, _ in items}
            before = {(p, u) for p, u, _ in prev}
            new, removed = len(now - before), len(before - now)
        out.append(
            {
                "snapshot": snap,
                "wiki": wiki,
                "tag": tag,
                "namespace": ns,
                "links": len(items),
                "pages": len({p for p, _, _ in items}),
                "hosts": len({h for _, _, h in items}),
                "new_links": new,
                "removed_links": removed,
                "all_links": total[(wiki, snap)],
            }
        )
    # A tag that vanished from a (wiki, namespace) still has its removals counted.
    present = {(r["snapshot"], r["wiki"], r["tag"], r["namespace"]) for r in out}
    for (snap, wiki, tag, ns), items in links.items():
        runs = order[wiki]
        i = runs.index(snap)
        if i + 1 < len(runs) and (runs[i + 1], wiki, tag, ns) not in present:
            out.append(
                {
                    "snapshot": runs[i + 1],
                    "wiki": wiki,
                    "tag": tag,
                    "namespace": ns,
                    "links": 0,
                    "pages": 0,
                    "hosts": 0,
                    "new_links": 0,
                    "removed_links": len(items),
                    "all_links": total[(wiki, runs[i + 1])],
                }
            )
    return out


def build_filter_additions(
    compare: list[dict[str, Any]],
    abuselog: list[dict[str, Any]],
    change_tag_revs: set[int],
    names: dict[str, frozenset[str]] | None = None,
) -> list[dict[str, Any]]:
    """One row per tagged link added by a revision that filter 1346 caught (a link whose URL
    points at a user page is counted in the summaries, never listed)."""
    action: dict[int, str] = {}
    for h in abuselog:
        if h.get("revid"):
            action[h["revid"]] = "tag" if "tag" in str(h.get("result")) else "log_only"
    latest: dict[int, dict] = {}
    for e in compare:
        latest[e["rev_id"]] = e
    out = []
    for rev, e in sorted(latest.items()):
        if e["status"] not in ("ok", "created"):
            continue
        user_page = e["namespace"] in models.USER_NAMESPACES
        for a in e["added"]:
            if names is not None and privacy.is_user_page_url(a["url"], names):
                continue
            out.append(
                {
                    "rev_id": None if user_page else rev,
                    "timestamp": datetime.strptime(e["timestamp"], "%Y-%m-%dT%H:%M:%SZ").replace(
                        tzinfo=timezone.utc
                    ),
                    "page_id": None if user_page else e["page_id"],
                    "namespace": e["namespace"],
                    "title": "" if user_page else e["title"],
                    "created_page": e["status"] == "created",
                    "url": a["url"],
                    "host": a["host"],
                    "tag": a["tag"],
                    "placement": a["placement"],
                    "wrapper": a["wrapper"],
                    "filter_action": action.get(
                        rev, "tag" if rev in change_tag_revs else "unknown"
                    ),
                    "in_change_tag": rev in change_tag_revs,
                }
            )
    return _dedupe_user_rows(out)


def _dedupe_user_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Same link added twice in one user-page revision: keep one (their ids are dropped)."""
    seen: set[tuple] = set()
    out = []
    for r in rows:
        k = (r["rev_id"], r["timestamp"], r["url"], r["namespace"])
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


# -- the history, the page views and the rules ------------------------------------------------


def read_history(path: Path) -> dict[str, dict[str, Any]]:
    """Each task's result by key; a page worked on again replaces its earlier lines."""
    out: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return out
    for line in read_manifest(path):
        for r in line.get("results", []):
            out[r["key"]] = r
    return out


def _utc(text: str | None) -> datetime | None:
    if not text:
        return None
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def filter_key(rev_id: int, url: str) -> str:
    """The history task key of a link that the English filter route saw being added."""
    return "f" + models.link_id("enwiki", rev_id, url)[1:]


Views = dict[tuple[str, int], dict[str, int]]


def read_views(path: Path) -> tuple[Views, date | None]:
    """Daily views by (wiki, page_id), as {YYYYMMDD: views}; and the last day fetched."""
    out: Views = {}
    last: date | None = None
    if not path.exists():
        return out, last
    for e in read_manifest(path):
        if e.get("status") != "ok":
            continue
        out[(e["wiki"], e["page_id"])] = e["views"]
        end = run_date(e["end"])
        last = end if last is None else max(last, end)
    return out, last


def views_between(series: dict[str, int], start: date, stop: date) -> int:
    """Views on the days from ``start`` up to, not including, ``stop``."""
    lo, hi = start.strftime("%Y%m%d"), stop.strftime("%Y%m%d")
    return sum(v for d, v in series.items() if lo <= d < hi)


def read_bot_marks(path: Path) -> dict[tuple[str, int], str]:
    """Each removing revision's bot mark, by (wiki, revision id): yes, no or unknown."""
    if not path.exists():
        return {}
    return {(e["wiki"], int(e["rev"])): e["removed_by_bot"] for e in read_manifest(path)}


def add_history(
    links: list[dict[str, Any]],
    history: dict[str, dict[str, Any]],
    views: Views | None = None,
    last_day: date | None = None,
    marks: dict[tuple[str, int], str] | None = None,
) -> list[dict[str, Any]]:
    """Fill each article link's revisions, removal type and readers while present.

    ``views_while_present`` counts the days from the adding day up to the removal day (not
    included), or through ``last_day`` for a link still present; it stays empty when either
    end is not dated or the page's views were not fetched.
    """
    from datetime import timedelta

    for link in links:
        h = history.get(link["link_id"])
        if h is None or link["namespace"] != 0:
            continue
        link["add_status"] = h["add_status"] or None
        link["added_rev_id"] = h["added_rev"]
        link["added_at"] = _utc(h["added_at"])
        link["added_before_tag"] = added_before_tag(link["tag"], link["added_at"])
        if link["status"] == "gone":
            link["remove_status"] = h["remove_status"] or None
            link["removed_rev_id"] = h["removed_rev"]
            link["removed_at"] = _utc(h["removed_at"])
            link["removal_type"] = h["removal_type"] or "unknown"
            if h["removed_rev"]:
                link["removed_by_bot"] = (marks or {}).get((link["wiki"], h["removed_rev"]))
        series = (views or {}).get((link["wiki"], link["page_id"]))
        if series is None or link["added_at"] is None or last_day is None:
            continue
        start = link["added_at"].date()
        if link["status"] == "present":
            stop = last_day + timedelta(days=1)
        elif link["removed_at"] is not None:
            stop = link["removed_at"].date()
        else:
            continue
        link["views_while_present"] = views_between(series, start, stop)
    return links


def add_filter_history(
    additions: list[dict[str, Any]],
    links: list[dict[str, Any]],
    history: dict[str, dict[str, Any]],
    marks: dict[tuple[str, int], str] | None = None,
) -> list[dict[str, Any]]:
    """Whether a snapshot holds each English filter-route link, and, for an article link that
    none holds, its removal."""
    en = {(r["page_id"], r["url"]) for r in links if r["wiki"] == "enwiki"}
    starts = tag_starts()
    for a in additions:
        a["added_before_tag"] = added_before_tag(a["tag"], a["timestamp"], starts)
        if a["page_id"] is None:
            continue
        a["reached_snapshot"] = (a["page_id"], a["url"]) in en
        if a["reached_snapshot"] or a["rev_id"] is None:
            continue
        h = history.get(filter_key(a["rev_id"], a["url"]))
        if h is None:
            continue
        a["remove_status"] = h["remove_status"] or None
        a["removed_rev_id"] = h["removed_rev"]
        a["removed_at"] = _utc(h["removed_at"])
        a["removal_type"] = h["removal_type"] or None
        if h["removed_rev"]:
            a["removed_by_bot"] = (marks or {}).get(("enwiki", h["removed_rev"]))
    return additions


def read_rules(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    for r in read_manifest(path):
        r = dict(r)
        r["last_edit"] = _utc(r.get("last_edit"))
        r["read_on"] = date.fromisoformat(r["read_on"])
        out.append(r)
    return out


# -- command line -----------------------------------------------------------------------------


def build_all(
    raw: Path,
    pages_dir: Path,
    filter_dir: Path,
    out: Path,
    page_dumps: Path | None = None,
    names_file: Path = NAMES_FILE,
    history_file: Path | None = None,
    views_file: Path | None = None,
    rules_file: Path | None = None,
    marks_file: Path | None = None,
) -> dict[str, int]:
    snapshots = build_snapshots(raw)
    rows = raw_rows(raw, snapshots)
    pages = read_pages(pages_dir, page_dumps)
    names = privacy.load_names(names_file)
    link_snapshots = build_link_snapshots(rows, pages, names)
    history = read_history(history_file) if history_file else {}
    views, last_day = read_views(views_file) if views_file else ({}, None)
    marks = read_bot_marks(marks_file) if marks_file else {}
    links = add_history(build_links(link_snapshots, snapshots), history, views, last_day, marks)
    tables: dict[str, list[dict[str, Any]]] = {
        "snapshots": snapshots,
        "link_snapshots": link_snapshots,
        "links": links,
        "counts": build_counts(rows, pages, snapshots),
        "regimes": REGIMES,
    }
    rules = read_rules(rules_file) if rules_file else []
    if rules:
        tables["edition_rules"] = rules
    compare_path = filter_dir / "compare.jsonl"
    if compare_path.exists():
        import pyarrow.parquet as pq

        ct = sorted(Path("data/raw/filter1346").glob("enwiki-*-change_tag-*.parquet"))
        revs: set[int] = set()
        if ct:  # the newest run's (a tag stays on its revision, so it holds the older ones)
            col = pq.read_table(ct[-1], columns=["rev_id"]).column("rev_id").to_pylist()
            revs = {r for r in col if r is not None}
        tables["enwiki_filter_additions"] = add_filter_history(
            build_filter_additions(
                read_manifest(compare_path),
                read_manifest(filter_dir / "abuselog.jsonl"),
                revs,
                names,
            ),
            links,
            history,
            marks,
        )
    sizes = {}
    for name, rows_ in tables.items():
        write(name, validate(name, rows_, names), out)
        sizes[name] = len(rows_)
    return sizes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--raw", default="data/raw/backfill")
    b.add_argument("--pages", default="data/interim/pages")
    b.add_argument("--filter", default="data/interim/filter1346")
    b.add_argument("--out", default="data/interim/tables")
    b.add_argument("--page-dumps", default="data/raw/pages_dump")
    b.add_argument("--history", default=str(HISTORY_FILE))
    b.add_argument("--views", default=str(VIEWS_FILE))
    b.add_argument("--rules", default=str(RULES_FILE))
    b.add_argument("--marks", default=str(MARKS_FILE))
    v = sub.add_parser("validate")
    v.add_argument("folder")
    args = ap.parse_args(argv)
    if args.cmd == "build":
        sizes = build_all(
            Path(args.raw),
            Path(args.pages),
            Path(args.filter),
            Path(args.out),
            Path(args.page_dumps),
            history_file=Path(args.history),
            views_file=Path(args.views),
            rules_file=Path(args.rules),
            marks_file=Path(args.marks),
        )
        print(json.dumps(sizes))
    else:
        names = privacy.load_names(NAMES_FILE)
        for path in sorted(Path(args.folder).glob("*.parquet")):
            n = len(validate(path.stem, read(path), names))
            print(f"{path.stem}: {n} rows valid")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
