"""Which tagged links a revision added, from one ``action=compare`` against its parent.

The diff arrives as HTML and is read in memory only: the text of each side's lines is searched
for URLs, the tagged ones are counted on each side, and a link counts as added when the
revision's side holds it more often than the parent's side. Nothing of the diff is written; what
leaves this module are the revision id, its time, the page id and namespace, and the added
links (URL, host, tag). The request never asks for the user or the edit summary.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from chattagcite import patterns
from chattagcite.http import ApiError

#: Never ``user`` or ``comment``.
COMPARE_PROP = "diff|ids|title|timestamp"
_CELL = re.compile(r'<td class="([^"]*)"[^>]*>(.*?)</td>', re.S)
_TAG = re.compile(r"<[^>]+>")
_URL = re.compile(r"""(?:https?:)?//[^\s|\[\]<>"{}]+""", re.I)
#: Errors that mean the revision, or its text, is not public.
NOT_PUBLIC = frozenset(
    {"nosuchrevid", "missingcontent", "permissiondenied", "missingtitle", "nosuchpageid"}
)


def _clean(url: str) -> str:
    url = url.rstrip(".,;:'\"!?")
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1].rstrip(".,;:'\"!?")
    return url


def tagged_urls(text: str) -> list[tuple[str, list[patterns.Match]]]:
    """Every URL in ``text`` that carries a tag, with its matches, in order."""
    out = []
    for m in _URL.finditer(text):
        url = _clean(m.group(0))
        found = patterns.find(url)
        if found:
            out.append((url, found))
    return out


def sides(diff_html: str) -> tuple[list[str], list[str]]:
    """The text of the old side's lines and of the new side's lines of a table diff."""
    old: list[str] = []
    new: list[str] = []
    for m in _CELL.finditer(diff_html):
        cls, body = m.group(1), m.group(2)
        text = html.unescape(_TAG.sub("", body))
        if "diff-side-deleted" in cls or "diff-deletedline" in cls:
            old.append(text)
        elif "diff-side-added" in cls or "diff-addedline" in cls:
            new.append(text)
    return old, new


def added_links(old_lines: list[str], new_lines: list[str]) -> list[tuple[str, list]]:
    """Tagged links on the new side more often than on the old side (with their matches)."""
    before = Counter(u for line in old_lines for u, _ in tagged_urls(line))
    out = []
    seen: Counter[str] = Counter()
    for line in new_lines:
        for url, found in tagged_urls(line):
            seen[url] += 1
            if seen[url] > before[url]:
                out.append((url, found))
    return out


@dataclass(frozen=True)
class Added:
    """One tagged link added by a revision."""

    url: str
    host: str
    tag: str
    placement: str
    wrapper: str


@dataclass(frozen=True)
class RevResult:
    """What one revision did: its facts, and the tagged links it added (maybe none)."""

    rev_id: int
    status: str  # ok | created | not_public | error
    timestamp: str = ""
    page_id: int | None = None
    namespace: int | None = None
    title: str = ""
    parent_id: int | None = None
    added: tuple[Added, ...] = ()
    error: str = ""


def _added(pairs: list[tuple[str, list[patterns.Match]]]) -> tuple[Added, ...]:
    out = []
    for url, found in pairs:
        host = (urlsplit(url).hostname or "").lower() if "//" in url else ""
        out.append(
            Added(
                url=url,
                host=host,
                tag="|".join(m.tag for m in found),
                placement="|".join(m.placement for m in found),
                wrapper="|".join(m.wrapper for m in found),
            )
        )
    return tuple(out)


USER_NAMESPACES = frozenset({2, 3})


def from_compare(rev_id: int, data: dict[str, Any]) -> RevResult:
    """Read the answer of ``fromrev=REV&torelative=prev``: the parent is "from", REV is "to".

    A page creation has no "from" side; its diff is against an empty page.
    """
    c = data.get("compare", {})
    if c.get("torevid") != rev_id:
        return RevResult(rev_id, "error", error="unexpected direction")
    if c.get("totexthidden") or c.get("fromtexthidden"):
        return RevResult(rev_id, "not_public", error="texthidden")
    old, new = sides(c.get("body", ""))
    ns = c.get("tons")
    created = "fromrevid" not in c
    return RevResult(
        rev_id=rev_id,
        status="created" if created else "ok",
        timestamp=c.get("totimestamp", ""),
        page_id=c.get("toid"),
        namespace=ns,
        title="" if ns in USER_NAMESPACES else c.get("totitle", ""),
        parent_id=None if created else c.get("fromrevid"),
        added=_added(added_links(old, new)),
    )


def check_revision(client: Any, host: str, rev_id: int) -> RevResult:
    """One compare call against the parent revision; the diff is read in memory only."""
    try:
        data = client.action(
            host,
            {
                "action": "compare",
                "fromrev": str(rev_id),
                "torelative": "prev",
                "prop": COMPARE_PROP,
            },
        )
    except ApiError as exc:
        status = "not_public" if exc.code in NOT_PUBLIC else "error"
        return RevResult(rev_id, status, error=exc.code)
    return from_compare(rev_id, data)
