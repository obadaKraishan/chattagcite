"""Tagged links added on Wikipedias, from Wikimedia's EventStreams ``page-links-change``.

Each event of the stream lists the links a change added to and removed from one page, with the
page id, namespace, title, revision id and time. Events also carry ``performer``, the account
that made the change (its name can be an IP address): it is dropped as soon as an event is
read, with every other user field, and never kept. Of the rest only these facts leave this
module: the edition, the page id and namespace (no page id or revision on a user page), the
revision id, the time, the tagged URL and its tag.

The stream keeps a few days of history (the wikitech page says between 7 and 31 days,
depending on the stream; Kafka's default is 7), so ``since`` can replay past days. The service
closes a connection after 15 minutes, and the reader reconnects from the last event's time.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import IO, Any

from chattagcite import patterns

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
