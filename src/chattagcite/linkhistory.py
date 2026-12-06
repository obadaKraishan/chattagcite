"""The history of each tagged article link: the revision that added it and, for a link that is
gone, the revision that removed it and how.

The work is done page by page. A page's revisions are listed once (ids, times, sizes, edit tags
and content hashes; never the user or the edit summary) over the window that all its links
need. Each link is then found by a k-ary search over that list: a call fetches the text of a
few revisions, each text is searched for the link in memory, and the window narrows until one
revision remains. Texts are kept in memory only while the page is worked on, shared by all its
links, and never written anywhere. What leaves this module are revision ids, times, size
changes, edit tags, statuses and removal types.

Windows (all times UTC):

- a link that first appears in a snapshot after the edition's first was added after the start
  of the previous run (the 1st of that month) and before the end of its first snapshot's dump;
  if it is already in the page at the start, the search goes back further (a draft moved to
  the article namespace keeps its page id and history);
- a link in the edition's first snapshot was added after ``EARLIEST`` and survived to it;
- a gone link was removed after it was added and before the end of the dump of the first
  snapshot that no longer holds it;
- a link that the English filter route saw being added (a known revision) is searched for its
  removal from that revision on.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from chattagcite import history
from chattagcite.history import Rev

#: ChatGPT's public release (30 November 2022): no chatbot tag can be older.
EARLIEST = "2022-11-30T00:00:00Z"
#: About this much page text per content call, so a call stays fast and inside the API's
#: result size; the search tests ``k`` revisions per call, between 2 and ``K_MAX``.
MAX_CALL_BYTES = 1_500_000
K_MAX = 8
K_MIN = 2


@dataclass(frozen=True)
class Task:
    """One link of a page and what to find for it."""

    key: str
    url: str
    add_start: str  # a soft lower bound of the add search
    add_end: str  # the link is in the page at the last revision at or before this time
    gone: bool = False
    remove_end: str = ""  # a gone link is absent at the last revision at or before this time
    known_add_rev: int | None = None  # the filter route already knows the adding revision


@dataclass
class Result:
    """What was found for one link. Statuses:

    add_status: found | created_with_link | filter_route | not_in_source | added_before_earliest
        | hidden_text | no_revisions | add_rev_not_listed | page_missing
    remove_status ('' for a link still present): found | still_in_source | no_revision_after
        | hidden_text | page_missing | skipped
    """

    key: str
    add_status: str = ""
    added_rev: int | None = None
    added_at: str = ""
    added_delta: int | None = None
    added_tags: str = ""
    remove_status: str = ""
    removed_rev: int | None = None
    removed_at: str = ""
    removed_delta: int | None = None
    removed_tags: str = ""
    removal_type: str = ""
    #: The removing edit's summary marks it as an undo or a revert (None: not asked, or hidden).
    #: The summary itself is never kept.
    summary_revert: bool | None = None
    revisions: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


#: Removal types decided by the texts, which a revert's summary overrides.
TEXT_TYPES = frozenset({"tag_stripped", "section_removed", "citation_removed"})


class Summaries:
    """Whether a removing edit's summary marks it as an undo or a revert.

    The one exception to "never ask for an edit summary": for removing revisions only, the
    summary is requested with the edit tags, read in memory against English revert words and
    the edition's own undo and rollback summaries, and only the answer (yes or no) is kept. This
    request asks for no user field (the bot mark's own request does: ``botmark``). The editions'
    summary phrases come from their interface messages (one call per edition, kept in
    ``cache``).
    """

    def __init__(self, cache: Path | None = None) -> None:
        self.cache = cache
        self.phrases: dict[str, list[list[str]]] = {}
        if cache is not None and cache.exists():
            self.phrases = json.loads(cache.read_text(encoding="utf-8"))

    def phrases_of(self, client: Any, host: str) -> list[list[str]]:
        """The literal parts of each of the edition's undo and rollback messages."""
        if host not in self.phrases:
            data = client.action(
                host,
                {
                    "meta": "allmessages",
                    "ammessages": "|".join(history.REVERT_MESSAGES),
                    "uselang": "content",
                },
            )
            found: list[list[str]] = []
            for m in data.get("query", {}).get("allmessages", []):
                parts = history.message_parts(m.get("content", "")) if "missing" not in m else []
                if parts and parts not in found:
                    found.append(parts)
            self.phrases[host] = found
            if self.cache is not None:
                self.cache.parent.mkdir(parents=True, exist_ok=True)
                self.cache.write_text(json.dumps(self.phrases, ensure_ascii=False, indent=1))
        return self.phrases[host]

    def says_revert(self, client: Any, host: str, revids: list[int]) -> dict[int, bool | None]:
        """Each revision's answer; the summaries are read here and dropped."""
        phrases = self.phrases_of(client, host)
        out: dict[int, bool | None] = {}
        for i in range(0, len(revids), history.MAX_CONTENT_REVS):
            chunk = revids[i : i + history.MAX_CONTENT_REVS]
            data = client.action(
                host,
                {
                    "prop": "revisions",
                    "revids": "|".join(map(str, chunk)),
                    "rvprop": "ids|tags|comment",
                },
            )
            for page in data.get("query", {}).get("pages", []):
                for r in page.get("revisions", []):
                    summary = None if r.get("commenthidden") else r.get("comment")
                    out[r["revid"]] = history.summary_says_revert(summary, phrases)
                    r.pop("comment", None)
        return out


def apply_summaries(
    client: Any, host: str, results: list[Result], summaries: Summaries
) -> list[Result]:
    """Ask the summaries of the removing revisions whose type came from the texts; a revert's
    summary makes the removal a revert (redirects and reverts by tag or hash are decided
    before, and a hidden text stays unknown)."""
    revs = sorted(
        {
            r.removed_rev
            for r in results
            if r.remove_status == "found" and r.removal_type in TEXT_TYPES and r.removed_rev
        }
    )
    if not revs:
        return results
    says = summaries.says_revert(client, host, revs)
    for r in results:
        if r.removed_rev in says and r.removal_type in TEXT_TYPES:
            r.summary_revert = says[r.removed_rev]
            if says[r.removed_rev]:
                r.removal_type = "revert"
    return results


#: Removal types that the paragraph and reference rules decide between.
BLOCK_TYPES = frozenset({"section_removed", "citation_removed"})
#: Revisions per content call when typing removals again (texts of one page, often large).
RETYPE_CHUNK = 4


def fetch_with_parents(
    client: Any, host: str, revids: list[int]
) -> dict[int, tuple[int, str | None]]:
    """Each revision's parent id and text (None when hidden), in memory only."""
    out: dict[int, tuple[int, str | None]] = {}
    for i in range(0, len(revids), RETYPE_CHUNK):
        params: dict[str, Any] = {
            "prop": "revisions",
            "revids": "|".join(map(str, revids[i : i + RETYPE_CHUNK])),
            "rvprop": "ids|content",
            "rvslots": "main",
        }
        while True:
            data = client.action(host, params)
            for page in data.get("query", {}).get("pages", []):
                for r in page.get("revisions", []):
                    main = r.get("slots", {}).get("main", {})
                    text = None if main.get("texthidden") else main.get("content")
                    out[r["revid"]] = (r.get("parentid", 0), text)
            if "continue" not in data:
                break
            params = {**params, **data["continue"]}
    return out


def retype_texts(client: Any, host: str, results: list[Result], urls: dict[str, str]) -> int:
    """Type again, from their two texts, the removals the paragraph and reference rules decide
    (``section_removed`` or ``citation_removed``) and those a summary made reverts (their type
    from the texts comes back, for the summary to be asked again); a removal whose texts cannot
    be read keeps its type. Returns how many changed. The texts are read in memory only."""
    need = [
        r
        for r in results
        if r.remove_status == "found"
        and r.removed_rev
        and (r.removal_type in BLOCK_TYPES or (r.removal_type == "revert" and r.summary_revert))
    ]
    if not need:
        return 0
    got = fetch_with_parents(client, host, sorted({r.removed_rev for r in need}))
    parents = sorted({p for p, _ in got.values() if p})
    before: dict[int, str | None] = {}
    for i in range(0, len(parents), RETYPE_CHUNK):
        before.update(fetch_texts(client, host, parents[i : i + RETYPE_CHUNK]))
    changed = 0
    for r in need:
        parent, after = got.get(r.removed_rev, (0, None))
        old = before.get(parent)
        if old is None or after is None:
            continue
        rev = Rev(
            revid=r.removed_rev,
            parentid=parent,
            timestamp=r.removed_at,
            size=len(after),
            delta=r.removed_delta,
            tags=tuple(x for x in r.removed_tags.split("|") if x),
            sha1="",
        )
        new = history.removal_type(old, after, urls[r.key], rev)
        if new != r.removal_type:
            r.removal_type = new
            changed += 1
    del got, before
    return changed


class Counting:
    """A client wrapper that counts Action API calls."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.calls = 0

    def action(self, host: str, params: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        return self.client.action(host, params)


def list_revisions(
    client: Any, host: str, page_id: int, start: str, end: str
) -> tuple[list[Rev], bool]:
    """The page's revisions from ``start`` to ``end``, oldest first; and whether it is missing."""
    params = {
        "prop": "revisions",
        "pageids": str(page_id),
        "rvprop": "ids|timestamp|size|tags|sha1",
        "rvlimit": "max",
        "rvdir": "newer",
        "rvstart": start,
        "rvend": end,
    }
    out: list[Rev] = []
    prev: int | None = None
    while True:
        data = client.action(host, params)
        pages = data.get("query", {}).get("pages", [])
        if not pages or pages[0].get("missing") or pages[0].get("invalid"):
            return [], True
        for r in pages[0].get("revisions", []):
            size = r.get("size", 0)
            out.append(
                Rev(
                    revid=r["revid"],
                    parentid=r.get("parentid", 0),
                    timestamp=r["timestamp"],
                    size=size,
                    delta=size - prev if prev is not None else None,
                    tags=tuple(r.get("tags", [])),
                    sha1=r.get("sha1", ""),
                )
            )
            prev = size
        if "continue" not in data:
            return out, False
        params = {**params, **data["continue"]}


def fetch_texts(client: Any, host: str, revids: list[int]) -> dict[int, str | None]:
    """The text of each revision, in memory only; None when hidden or not returned.

    Follows the API's continuation when a large answer is split.
    """
    out: dict[int, str | None] = {}
    for i in range(0, len(revids), history.MAX_CONTENT_REVS):
        params: dict[str, Any] = {
            "prop": "revisions",
            "revids": "|".join(map(str, revids[i : i + history.MAX_CONTENT_REVS])),
            "rvprop": "ids|content",
            "rvslots": "main",
        }
        while True:
            data = client.action(host, params)
            for page in data.get("query", {}).get("pages", []):
                for r in page.get("revisions", []):
                    main = r.get("slots", {}).get("main", {})
                    if main.get("texthidden"):
                        out[r["revid"]] = None
                    elif "content" in main:
                        out[r["revid"]] = main["content"]
            if "continue" not in data:
                break
            params = {**params, **data["continue"]}
    return out


def choose_k(revs: list[Rev]) -> int:
    """How many revisions one content call may ask for, from the page's largest size."""
    biggest = max((r.size for r in revs), default=0)
    if biggest <= 0:
        return K_MAX
    return max(K_MIN, min(K_MAX, MAX_CALL_BYTES // biggest))


def last_at_or_before(revs: list[Rev], when: str) -> int:
    """The index of the last revision at or before ``when`` (-1 if none)."""
    idx = -1
    for i, r in enumerate(revs):
        if r.timestamp <= when:
            idx = i
        else:
            break
    return idx


def first_at_or_after(revs: list[Rev], when: str) -> int:
    for i, r in enumerate(revs):
        if r.timestamp >= when:
            return i
    return len(revs)


class Hidden(Exception):
    """A text the search needed is hidden."""


@dataclass
class Page:
    """One page's revisions and the texts read so far (in memory only)."""

    client: Any
    host: str
    page_id: int
    revs: list[Rev] = field(default_factory=list)
    texts: dict[int, str | None] = field(default_factory=dict)
    k: int = K_MAX
    start: str = ""
    end: str = ""

    def load(self, start: str, end: str) -> bool:
        """List the revisions; False if the page no longer exists."""
        self.revs, missing = list_revisions(self.client, self.host, self.page_id, start, end)
        self.start, self.end = start, end
        self.k = choose_k(self.revs)
        return not missing

    def extend_back(self, start: str) -> None:
        """List older revisions, down to ``start``, before the ones already listed."""
        if start >= self.start:
            return
        older, _ = list_revisions(self.client, self.host, self.page_id, start, self.start)
        known = {r.revid for r in self.revs}
        self.revs = [r for r in older if r.revid not in known] + self.revs
        self.start = start
        self.k = choose_k(self.revs)

    def ensure(self, idx: list[int]) -> None:
        want = [self.revs[i].revid for i in idx if self.revs[i].revid not in self.texts]
        for j in range(0, len(want), self.k):
            chunk = want[j : j + self.k]
            got = fetch_texts(self.client, self.host, chunk)
            for revid in chunk:
                self.texts[revid] = got.get(revid)

    def present(self, i: int, url: str) -> bool | None:
        return history.has_link(self.texts.get(self.revs[i].revid), url)

    def search(
        self, lo: int, hi: int, pred: Callable[[int], bool | None], must: int | None = None
    ) -> int:
        """The first index in ``lo..hi`` where ``pred`` is True, ``hi`` assumed True.

        ``must`` is asked in the first round with the search's own points. Raises Hidden.
        """
        n = hi - lo + 1
        first = {"done": must is None}

        def probe(js: list[int]) -> dict[int, bool | None]:
            idx = [lo + j for j in js]
            if not first["done"]:
                idx.append(must)  # type: ignore[arg-type]
                first["done"] = True
            self.ensure(idx)
            return {j: pred(lo + j) for j in js}

        found, _ = history.kary_search(n, probe, k=self.k)
        if found is None:
            raise Hidden
        return lo + found


def run_page(
    client: Any,
    host: str,
    page_id: int,
    tasks: list[Task],
    summaries: Summaries | None = None,
) -> list[Result]:
    """Find the adding and removing revisions of each task's link on one page."""
    page = Page(client, host, page_id)
    start = min(t.add_start for t in tasks)
    end = max(max(t.add_end, t.remove_end) for t in tasks)
    if not page.load(start, end):
        return [
            Result(
                t.key,
                add_status="page_missing",
                remove_status="page_missing" if t.gone else "",
                removal_type="article_deleted" if t.gone else "",
            )
            for t in tasks
        ]
    results = [_run_task(page, t) for t in tasks]
    if summaries is not None:
        apply_summaries(client, host, results, summaries)
    return results


def _verify(page: Page, i: int, pred: Callable[[int], bool | None]) -> bool | None:
    page.ensure([i])
    return pred(i)


def _run_task(page: Page, t: Task) -> Result:
    res = Result(t.key)
    revs = page.revs
    res.revisions = len(revs)
    # 1. the adding revision
    if t.known_add_rev is not None:
        a = next((i for i, r in enumerate(revs) if r.revid == t.known_add_rev), None)
        if a is None:
            res.add_status = "add_rev_not_listed"
            return _skip_removal(res, t)
        ok = _verify(page, a, lambda i: page.present(i, t.url))
        if ok is None:
            res.add_status = "hidden_text"
            return _skip_removal(res, t)
        if not ok:
            res.add_status = "not_in_source"
            return _skip_removal(res, t)
        res.add_status = "filter_route"
    else:
        a_or_status = _find_add(page, t)
        if isinstance(a_or_status, str):
            res.add_status = a_or_status
            return _skip_removal(res, t)
        a = a_or_status
        revs = page.revs  # the list may have grown backwards
        res.revisions = len(revs)
        res.add_status = "created_with_link" if revs[a].parentid == 0 else "found"
    rev = revs[a]
    res.added_rev, res.added_at = rev.revid, rev.timestamp
    res.added_delta = rev.size if rev.parentid == 0 else rev.delta
    res.added_tags = "|".join(rev.tags)
    if not t.gone:
        return res
    # 2. the removing revision
    e = last_at_or_before(revs, t.remove_end)
    if e <= a:
        res.remove_status = "no_revision_after"
        res.removal_type = "unknown"
        return res

    def absent(i: int) -> bool | None:
        p = page.present(i, t.url)
        return None if p is None else not p

    try:
        r = page.search(a + 1, e, absent, must=e)
    except Hidden:
        res.remove_status, res.removal_type = "hidden_text", "unknown"
        return res
    page.ensure([e])
    end_absent = absent(e)
    if end_absent is None:
        res.remove_status, res.removal_type = "hidden_text", "unknown"
        return res
    if not end_absent:
        res.remove_status, res.removal_type = "still_in_source", "unknown"
        return res
    page.ensure([r - 1, r])
    removing = revs[r]
    adding_parent = next((x.sha1 for x in revs if x.revid == rev.parentid), None)
    res.remove_status = "found"
    res.removed_rev, res.removed_at = removing.revid, removing.timestamp
    res.removed_delta = removing.delta
    res.removed_tags = "|".join(removing.tags)
    res.removal_type = history.removal_type(
        page.texts.get(revs[r - 1].revid),
        page.texts.get(removing.revid),
        t.url,
        removing,
        adding_parent,
        frozenset(x.sha1 for x in revs[: r - 1] if x.sha1),
    )
    return res


def _skip_removal(res: Result, t: Task) -> Result:
    if t.gone:
        res.remove_status, res.removal_type = "skipped", "unknown"
    return res


def _find_add(page: Page, t: Task) -> int | str:
    """The index of the adding revision, or a status."""
    e = last_at_or_before(page.revs, t.add_end)
    if e < 0:
        return "no_revisions"

    def pres(i: int) -> bool | None:
        return page.present(i, t.url)

    s = min(first_at_or_after(page.revs, t.add_start), e)
    try:
        a = page.search(s, e, pres, must=e)
        page.ensure([e])
        ok = pres(e)
        if ok is None:
            return "hidden_text"
        if not ok:
            return "not_in_source"
        if a == s and s > 0 and page.revs[a].parentid != 0:
            a = page.search(0, e, pres)  # already there: look at the older revisions listed
        if a == 0 and page.revs[0].parentid != 0 and page.start > EARLIEST:
            # Still there at the oldest listed revision: list back to EARLIEST (a draft moved
            # to the articles keeps its page id and history).
            before = len(page.revs)
            page.extend_back(EARLIEST)
            shift = len(page.revs) - before
            if shift:
                a = page.search(0, e + shift, pres)
    except Hidden:
        return "hidden_text"
    if a == 0 and page.revs[0].parentid != 0:
        # The oldest listed revision holds the link. Its parent is older than the window: when
        # the page was not edited between EARLIEST and the adding edit, that edit is the first
        # one listed, so the parent's text decides.
        parent = page.revs[0].parentid
        if parent not in page.texts:
            page.texts.update(fetch_texts(page.client, page.host, [parent]))
        before = history.has_link(page.texts.get(parent), t.url)
        if before is None:
            return "hidden_text"
        if before:
            return "added_before_earliest"
    return a


def page_needs_work(job: dict[str, Any], line: dict[str, Any] | None) -> bool:
    """Whether a page's latest result line still answers its job: the monthly update asks again
    for a page with a link it has no result for, a link now gone whose removal was not searched,
    or a line that ended in an error. A page whose job did not change is not asked again."""
    if line is None or "error" in line:
        return True
    have = {r["key"]: r for r in line.get("results", [])}
    for t in job.get("tasks", []):
        r = have.get(t["key"])
        if r is None:
            return True
        if t.get("gone") and not r.get("remove_status"):
            return True
    return False
