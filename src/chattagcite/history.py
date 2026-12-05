"""Find the revision that added a tagged link, and the one that removed it.

Page text is fetched only to test whether a link is present. It stays in memory, is searched
for the link, and is never written anywhere; what leaves this module are revision ids,
timestamps, size changes, edit tags and a removal type. No request asks for a user name or id.

The search assumes the link, once added, stays until it is removed: it looks for the change
from absent to present (or present to absent) among the revisions of a time window, testing
several revisions per call (a k-ary search) to save calls.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit

from chattagcite import patterns

#: Edit tags that mark a revert (MediaWiki's change tags).
REVERT_TAGS = frozenset({"mw-undo", "mw-rollback", "mw-manual-revert"})
#: The largest number of revisions whose text one call may ask for.
MAX_CONTENT_REVS = 50


@dataclass(frozen=True)
class Rev:
    """A revision's facts: id, parent, time, size, size change, tags and content hash."""

    revid: int
    parentid: int
    timestamp: str
    size: int
    delta: int | None
    tags: tuple[str, ...]
    sha1: str


def list_revisions(
    client: Any, host: str, pageid: int, start: str, end: str
) -> tuple[list[Rev], int]:
    """The page's revisions from ``start`` to ``end`` (ISO times), oldest first; and the calls."""
    params = {
        "prop": "revisions",
        "pageids": str(pageid),
        "rvprop": "ids|timestamp|size|tags|sha1",
        "rvlimit": "max",
        "rvdir": "newer",
        "rvstart": start,
        "rvend": end,
    }
    out: list[Rev] = []
    calls = 0
    prev_size: int | None = None
    while True:
        data = client.action(host, params)
        calls += 1
        pages = data.get("query", {}).get("pages", [])
        for r in pages[0].get("revisions", []) if pages else []:
            size = r.get("size", 0)
            delta = size - prev_size if prev_size is not None else None
            out.append(
                Rev(
                    revid=r["revid"],
                    parentid=r.get("parentid", 0),
                    timestamp=r["timestamp"],
                    size=size,
                    delta=delta,
                    tags=tuple(r.get("tags", [])),
                    sha1=r.get("sha1", ""),
                )
            )
            prev_size = size
        if "continue" not in data:
            return out, calls
        params = {**params, **data["continue"]}


def contents(client: Any, host: str, revids: list[int]) -> dict[int, str | None]:
    """The text of each revision, in memory only (None when hidden)."""
    out: dict[int, str | None] = {}
    for i in range(0, len(revids), MAX_CONTENT_REVS):
        chunk = revids[i : i + MAX_CONTENT_REVS]
        data = client.action(
            host,
            {
                "prop": "revisions",
                "revids": "|".join(map(str, chunk)),
                "rvprop": "ids|content",
                "rvslots": "main",
            },
        )
        for page in data.get("query", {}).get("pages", []):
            for r in page.get("revisions", []):
                main = r.get("slots", {}).get("main", {})
                out[r["revid"]] = None if main.get("texthidden") else main.get("content", "")
    return out


def needles(url: str) -> list[str]:
    """Strings whose presence in page source shows the link: its path and query, as written."""
    m = re.match(r"^(?:[a-z][a-z0-9+.-]*:)?//[^/?#]*(.*)$", url, re.I)
    rest = m.group(1) if m else url
    if len(patterns.strip_tag(rest)) < 12:  # too short alone: use the URL without its scheme
        rest = re.sub(r"^(?:[a-z][a-z0-9+.-]*:)?//(?:www\.)?", "", url, flags=re.I)
    out = [rest, rest.replace("&", "&amp;")]
    decoded = unquote(rest)
    if decoded != rest:  # the page may hold the link percent-decoded
        out += [decoded, decoded.replace("&", "&amp;")]
    return out


def has_link(text: str | None, url: str) -> bool | None:
    """Whether page source holds the link (None when the text is hidden)."""
    if text is None:
        return None
    return any(n in text for n in needles(url))


def kary_search(
    n: int,
    probe: Callable[[list[int]], dict[int, bool | None]],
    k: int = 8,
    known: dict[int, bool | None] | None = None,
) -> tuple[int | None, int]:
    """The first index i in 0..n-1 where a monotonic predicate (False... then True) is True.

    ``probe`` takes indices and returns the predicate for each (one call per round). Index
    ``n - 1`` is assumed True. Returns (index or None if the predicate is True at 0 is
    unknown, rounds). Index 0 being True means the change happened before the window.
    """
    seen: dict[int, bool | None] = dict(known or {})
    lo, hi = -1, n - 1  # predicate(lo) is False (virtual), predicate(hi) is True
    rounds = 0
    while hi - lo > 1:
        span = hi - lo - 1
        step = max(1, -(-span // (k + 1)))
        points = list(range(lo + step, hi, step))[:k] or [lo + 1]
        if lo == -1 and 0 not in points:
            points = [0, *points[: k - 1]]
        ask = [i for i in points if i not in seen]
        if ask:
            seen.update(probe(ask))
            rounds += 1
        new_lo, new_hi = lo, hi
        for i in sorted(points):
            val = seen.get(i)
            if val is None:
                return None, rounds
            if val:
                new_hi = i
                break
            new_lo = i
        if (new_lo, new_hi) == (lo, hi):  # pragma: no cover - defensive
            break
        lo, hi = new_lo, new_hi
    return hi, rounds


#: A redirect in any language: ``#`` and the magic word, then a link (``#REDIRECT [[X]]``,
#: ``#ПЕРЕНАПРАВЛЕНИЕ [[X]]``, ``#WEITERLEITUNG [[X]]``...).
_REDIRECT = re.compile(r"\A\s*#[^\s\[\]]+\s*:?\s*\[\[")
_HEADING = re.compile(r"(?m)^==+[^=\n]+==+\s*$")


def base_needle(url: str) -> str | None:
    """The link's host and path without its query or fragment, or None when the path is too
    short to stand for one source (a site's home page)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = (parts.netloc or "").lower()
    host = host[4:] if host.startswith("www.") else host
    if len(parts.path.strip("/")) < 4:
        return None
    return host + parts.path


def removal_type(
    before: str | None,
    after: str | None,
    url: str,
    removing: Rev,
    adding_parent_sha1: str | None = None,
) -> str:
    """The kind of removal, from the texts just before and after the removing revision.

    revert           the removing edit is tagged as a revert, or restores the text from
                     before the adding edit (same content hash)
    tag_stripped     the link without the tag, or its address without the query, is in the
                     page as often as before (the citation stayed, the tag went)
    article_redirected  the page became a redirect
    section_removed  a section heading went with the link
    citation_removed the link went, and nothing above applies
    unknown          a text is hidden
    """
    if before is None or after is None:
        return "unknown"
    if set(removing.tags) & REVERT_TAGS:
        return "revert"
    if adding_parent_sha1 and removing.sha1 == adding_parent_sha1:
        return "revert"
    stripped = patterns.strip_tag(url)
    candidates = [needles(stripped)[0]] if stripped != url else []
    base = base_needle(url)
    if base:
        candidates.append(base)
    for needle in candidates:  # the source stayed as often as before: only the tag went
        if _count(after, needle) >= _count(before, needle) > 0:
            return "tag_stripped"
    if _REDIRECT.match(after):
        return "article_redirected"
    if len(_HEADING.findall(after)) < len(_HEADING.findall(before)):
        return "section_removed"
    return "citation_removed"


def _count(text: str, needle: str) -> int:
    return text.count(needle) + (text.count(unquote(needle)) if unquote(needle) != needle else 0)
