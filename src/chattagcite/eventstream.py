"""Tagged links added to and removed from Wikipedias, from Wikimedia's EventStreams
``page-links-change``.

Each event of the stream lists the links a change added to and removed from one page, with the
page id, namespace, title, revision id and time. Events also carry ``performer``, the account
that made the change (its name can be an IP address): only its yes/no bot flag
(``performer.user_is_bot``) is read, and then ``performer`` is dropped with every other user
field and never kept. Of the rest only these facts leave this module: the edition, the
namespace and page id, the title of an article (namespace 0) only, the revision id, the time,
the tagged URL and its tag, whether the change was made by a bot, and the event's stream
position (topic and offset). A change on a user page (namespaces 2 and 3), and a tagged URL
whose target is a user page, is counted, never listed: no page id, title or revision is kept.

The stream keeps a few days of history (the wikitech page says between 7 and 31 days,
depending on the stream; Kafka's default is 7), so ``since`` can replay past days. The service
closes a connection after 15 minutes, and the reader reconnects from the last event's time.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import IO, Any

from chattagcite import patterns, privacy

STREAM_URL = "https://stream.wikimedia.org/v2/stream/page-links-change"
USER_NAMESPACES = frozenset({2, 3})
#: Fields that hold a person, dropped on read.
DROP = ("performer", "user", "user_text", "user_id", "comment", "parsedcomment")


def sse_events(src: IO[bytes], chunk: int = 1 << 16) -> Iterator[tuple[str, str]]:
    """(event id, data) of each ``message`` event of a server-sent event stream."""
    buf = b""
    ev: dict[str, list[str]] = {}
    while True:
        block = src.read(chunk)
        if not block:
            return
        buf += block
        *lines, buf = buf.split(b"\n")
        for raw in lines:
            line = raw.decode("utf-8", "replace").rstrip("\r")
            if not line:
                if ev.get("data") and ev.get("event", ["message"])[0] == "message":
                    yield "".join(ev.get("id", [""])), "\n".join(ev["data"])
                ev = {}
                continue
            if line.startswith(":"):
                continue
            name, _, value = line.partition(":")
            ev.setdefault(name, []).append(value[1:] if value.startswith(" ") else value)


@dataclass(frozen=True)
class TaggedAdd:
    """A tagged external link that one change added to one Wikipedia page."""

    wiki: str
    page_id: int | None  # None on a user page
    namespace: int
    rev_id: int | None  # None on a user page
    dt: str
    url: str
    tag: str


def is_wikipedia(event: dict[str, Any]) -> bool:
    domain = str(event.get("meta", {}).get("domain", ""))
    return domain.endswith(".wikipedia.org") and str(event.get("database", "")).endswith("wiki")


def tagged_adds(event: dict[str, Any]) -> list[TaggedAdd]:
    """The tagged external links an event added, on a Wikipedia; user fields dropped first."""
    for key in DROP:
        event.pop(key, None)
    if not is_wikipedia(event):
        return []
    ns = event.get("page_namespace")
    user_page = ns in USER_NAMESPACES
    out = []
    for link in event.get("added_links") or []:
        if not link.get("external"):
            continue
        url = str(link.get("link", ""))
        found = patterns.find(url)
        if not found:
            continue
        out.append(
            TaggedAdd(
                wiki=str(event["database"]),
                page_id=None if user_page else event.get("page_id"),
                namespace=int(ns) if ns is not None else -1,
                rev_id=None if user_page else event.get("rev_id"),
                dt=str(event.get("meta", {}).get("dt", "")),
                url=url,
                tag="|".join(m.tag for m in found),
            )
        )
    return out


def parse(data: str) -> dict[str, Any] | None:
    try:
        event = json.loads(data)
    except ValueError:
        return None
    if not isinstance(event, dict) or event.get("meta", {}).get("domain") == "canary":
        return None
    for key in DROP:
        event.pop(key, None)
    return event


def read_event(data: str, keep_canary: bool = False) -> tuple[dict[str, Any] | None, bool | None]:
    """An event and its bot flag: ``performer.user_is_bot`` is read first, then ``performer``
    and every user field are dropped. None for text that is not an event, and for canary
    events (the service's hourly test events) unless ``keep_canary``: a reader that keeps
    stream positions needs them, since they take offsets in the topics."""
    try:
        event = json.loads(data)
    except ValueError:
        return None, None
    if not isinstance(event, dict):
        return None, None
    if event.get("meta", {}).get("domain") == "canary" and not keep_canary:
        return None, None
    performer = event.pop("performer", None)
    by_bot = None
    if isinstance(performer, dict) and isinstance(performer.get("user_is_bot"), bool):
        by_bot = performer["user_is_bot"]
    del performer
    for key in DROP:
        event.pop(key, None)
    return event, by_bot


@dataclass(frozen=True)
class Change:
    """A tagged external link one change added to or removed from a Wikipedia page that is not
    a user page. ``rev_id`` and ``event_time`` are kept for the jobs, not for publication."""

    wiki: str
    namespace: int
    page_id: int
    title: str | None  # articles (namespace 0) only
    action: str  # added | removed
    url: str
    tag: str
    rev_id: int | None
    event_time: str
    by_bot: bool | None
    topic: str
    offset: int


@dataclass
class Counted:
    """Tagged links counted, never listed, by edition."""

    on_user_pages: int = 0
    to_user_pages: int = 0  # the URL's target is a user page (or an unknown wiki's prefixed page)
    namespace_unknown: int = 0


def _targets_user_page(url: str, names: dict[str, frozenset[str]]) -> bool:
    """Whether a tagged URL points at a user page; a wiki whose names are not known counts as
    one when the title has a namespace-like prefix (the check fails closed)."""
    try:
        return privacy.is_user_page_url(url, names)
    except privacy.UnknownNamespaces:
        return True


def tagged_changes(
    event: dict[str, Any],
    by_bot: bool | None,
    names: dict[str, frozenset[str]],
    counted: dict[str, Counted],
) -> list[Change]:
    """The tagged links an event added and removed on a Wikipedia, as rows; those on user
    pages or pointing at one are added to ``counted`` (by edition) and not returned."""
    for key in DROP:
        event.pop(key, None)
    if not is_wikipedia(event):
        return []
    wiki = str(event["database"])
    meta = event.get("meta", {})
    ns = event.get("page_namespace")
    out: list[Change] = []
    for action, field in (("added", "added_links"), ("removed", "removed_links")):
        for link in event.get(field) or []:
            if not link.get("external"):
                continue
            url = str(link.get("link", ""))
            found = patterns.find(url)
            if not found:
                continue
            c = counted.setdefault(wiki, Counted())
            if ns is None:
                c.namespace_unknown += 1
                continue
            if int(ns) in USER_NAMESPACES:
                c.on_user_pages += 1
                continue
            if _targets_user_page(url, names):
                c.to_user_pages += 1
                continue
            title = event.get("page_title") if int(ns) == 0 else None
            out.append(
                Change(
                    wiki=wiki,
                    namespace=int(ns),
                    page_id=int(event["page_id"]),
                    title=str(title).replace("_", " ") if title is not None else None,
                    action=action,
                    url=url,
                    tag="|".join(m.tag for m in found),
                    rev_id=int(event["rev_id"]) if event.get("rev_id") is not None else None,
                    event_time=str(meta.get("dt", "")),
                    by_bot=by_bot,
                    topic=str(meta.get("topic", "")),
                    offset=int(meta.get("offset", -1)),
                )
            )
    return out
