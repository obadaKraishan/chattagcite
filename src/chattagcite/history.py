"""Find the revision that added a tagged link, and the one that removed it.

Page text is fetched only to test whether a link is present. It stays in memory, is searched
for the link, and is never written anywhere; what leaves this module are revision ids,
timestamps, size changes, edit tags and a removal type. No request here asks for a user name
or id.

The search assumes the link, once added, stays until it is removed: it looks for the change
from absent to present (or present to absent) among the revisions of a time window, testing
several revisions per call (a k-ary search) to save calls.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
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


#: Words that mark a revert in an edit summary (each edition's own undo and rollback summaries
#: are added from its interface messages).
REVERT_WORDS = re.compile(
    r"(?<!\w)(?:revert(?:ed|ing|s)?|rvv?|undid|undo(?:ne)?|restor(?:e|ed|ing)|"
    r"roll(?:ed)?[ -]?back|rollback|"
    r"prev(?:ious)?\.?\s+(?:rev(?:ision)?s?|versions?|ver)\.?)(?!\w)",
    re.I,
)
#: The interface messages of the undo and rollback summaries.
REVERT_MESSAGES = (
    "undo-summary",
    "undo-summary-anon",
    "undo-summary-username-hidden",
    "revertpage",
    "revertpage-nouser",
    "revertpage-anon",
)


def message_parts(text: str) -> list[str]:
    """The literal parts of an interface message, in order: its placeholders, links and
    templates cut out ("Undid revision", "by" of "Undid revision $1 by [[...]]"). Parts that
    are only punctuation or a single character are dropped."""
    for _ in range(3):
        text = re.sub(r"\{\{[^{}]*\}\}", "\x00", text)
    text = re.sub(r"\[\[[^\]]*\]\]|\$\d+", "\x00", text)
    parts = [
        x.strip(" ()[]:;,.-\u2013\u2014\uff08\uff09\uff0c\u3001\u3002") for x in text.split("\x00")
    ]
    return [x for x in parts if len(x) >= 2]


def _parts_in_order(summary: str, parts: list[str]) -> bool:
    pos = 0
    for part in parts:
        i = summary.find(part.casefold(), pos)
        if i < 0:
            return False
        pos = i + len(part)
    return True


def summary_says_revert(summary: str | None, messages: Iterable[list[str]] = ()) -> bool | None:
    """Whether an edit summary marks the edit as an undo or a revert (None when hidden): it
    holds an English revert word, or every literal part of one of the edition's undo or
    rollback messages, in order (as the undo button writes it).

    The summary is read here and nothing of it is returned but the answer."""
    if summary is None:
        return None
    if REVERT_WORDS.search(summary):
        return True
    low = summary.casefold()
    return any(parts and _parts_in_order(low, parts) for parts in messages)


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
    earlier_sha1s: frozenset[str] | set[str] = frozenset(),
) -> str:
    """The kind of removal, from the texts just before and after the removing revision; the
    first that fits, in this order (``article_deleted`` is decided before, from the page):

    article_redirected  the page became a redirect (in any language)
    revert           the removing edit carries a revert tag (undo, rollback, manual revert), or
                     its text is an earlier version's (the content hash of the revision before
                     the adding edit, or of any earlier revision listed)
    tag_stripped     the link without the tag, or its address without the query, is in the
                     page as often as before (the citation stayed, the tag went)
    section_removed  a section heading went with the link, or the paragraph or list that held
                     it is gone
    citation_removed the link went while the text around it stays
    unknown          a text is hidden

    A revert that only its summary announces is found after this, from the removing edit's
    summary (``linkhistory.Summaries``), the one summary ever requested.
    """
    if before is None or after is None:
        return "unknown"
    if _REDIRECT.match(after):
        return "article_redirected"
    if set(removing.tags) & REVERT_TAGS:
        return "revert"
    if removing.sha1 and (removing.sha1 == adding_parent_sha1 or removing.sha1 in earlier_sha1s):
        return "revert"
    stripped = patterns.strip_tag(url)
    candidates = [needles(stripped)[0]] if stripped != url else []
    base = base_needle(url)
    if base:
        candidates.append(base)
    for needle in candidates:  # the source stayed as often as before: only the tag went
        if _count(after, needle) >= _count(before, needle) > 0:
            return "tag_stripped"
    if len(_HEADING.findall(after)) < len(_HEADING.findall(before)):
        return "section_removed"
    if block_removed(before, after, url):
        return "section_removed"
    return "citation_removed"


_REF = re.compile(r"<ref[^>/]*/>|<ref[^>]*>.*?</ref>", re.S | re.I)
_TEMPLATE = re.compile(r"\{\{[^{}]*\}\}")
_EXT = re.compile(r"\[(?:https?:)?//[^\]\s]*(?:\s([^\]]*))?\]")
_MARKUP = re.compile(r"'{2,}|\[\[(?:[^|\]]*\|)?|\]\]|<[^>]+>|^[*#:;]+|^=+|=+$")
#: Prose shorter than this cannot tell whether the text around a citation stayed.
MIN_PROSE = 30


def _prose(line: str) -> str:
    """A line's own words: references, templates and link targets taken out."""
    text = _REF.sub(" ", line)
    for _ in range(3):  # nested templates, from the inside out
        text = _TEMPLATE.sub(" ", text)
    text = _EXT.sub(lambda m: m.group(1) or " ", text)
    text = re.sub(r"(?:https?:)?//\S+", " ", text)  # bare links
    text = _MARKUP.sub(" ", text.strip())
    return re.sub(r"\s+", " ", text).strip()


#: A paragraph stayed when at least this share of its old words are still there, in order, in
#: one line of the text after: it may have been expanded or rewritten around them.
KEPT_SHARE = 0.6
#: Words: runs of letters and digits, and each Chinese, Japanese or Korean character alone
#: (those scripts do not separate words with spaces).
_CJK = "\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af"
_WORD = re.compile(rf"[{_CJK}]|[^\W_{_CJK}]+")
_MARK = "\x00"


def words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text)]


def containment(old: str, new: str) -> float:
    """The share of ``old``'s words that are in ``new``, in the same order."""
    from difflib import SequenceMatcher

    a, b = words(old), words(new)
    if not a:
        return 0.0
    sm = SequenceMatcher(None, a, b, autojunk=False)
    return sum(m.size for m in sm.get_matching_blocks()) / len(a)


def _kept(piece: str, after_lines: list[str]) -> bool:
    """Whether the paragraph ``piece`` (prose) is still in the text: word for word, or most of
    its words, in order, in one line."""
    if piece in "\n".join(after_lines):
        return True
    old = words(piece)
    need = KEPT_SHARE * len(old)
    for line in after_lines:
        prose = _prose(line)
        if not prose:
            continue
        present = set(words(prose))
        if sum(w in present for w in old) < need:  # a quick bound before the alignment
            continue
        if containment(piece, prose) >= KEPT_SHARE:
            return True
    return False


def _link_at(text: str, url: str) -> int | None:
    found = [i for n in needles(url) if (i := text.find(n)) >= 0]
    return min(found) if found else None


def _cut_citation(before: str, url: str) -> tuple[list[str], int] | None:
    """The lines of ``before`` with the citation that holds the link cut out, and the index of
    the line it was in. A reference (``<ref>...</ref>``, over one line or several) is the
    citation when it holds the link; otherwise the link's own line is the place."""
    pos = _link_at(before, url)
    if pos is None:
        return None
    for m in _REF.finditer(before):
        if m.start() <= pos < m.end():
            cut = before[: m.start()] + _MARK + before[m.end() :]
            lines = cut.splitlines()
            return lines, next(i for i, x in enumerate(lines) if _MARK in x)
    lines = before.splitlines()
    hit = next((i for i, x in enumerate(lines) if has_link(x, url)), None)
    return None if hit is None else (lines, hit)


def block_removed(before: str, after: str, url: str) -> bool:
    """Whether the paragraph or list that held the link went with it.

    The citation that holds the link (its whole reference, over one line or several) is cut
    out, and the line it was in is read without its other references and templates: when its
    own prose is long enough, it decides (most of its words still there, in order, mean the
    paragraph stayed); when the line is little more than the citation (a list item), the lines
    next to it decide.
    """
    got = _cut_citation(before, url)
    if got is None:
        return False
    lines, hit = got
    after_lines = [x for x in after.splitlines() if x.strip()]
    prose = _prose(lines[hit].replace(_MARK, " "))
    if len(prose) >= MIN_PROSE:
        return not _kept(prose, after_lines)
    near = []
    for step in (-1, 1):
        j = hit + step
        while 0 <= j < len(lines) and not lines[j].strip():
            j += step
        # a heading bounds the block; it is not part of it
        if 0 <= j < len(lines) and not has_link(lines[j], url) and not _HEADING.match(lines[j]):
            near.append(lines[j].strip())
    if not near:
        return False
    after_set = {x.strip() for x in after_lines}
    return all(x not in after_set for x in near)


def _count(text: str, needle: str) -> int:
    return text.count(needle) + (text.count(unquote(needle)) if unquote(needle) != needle else 0)
