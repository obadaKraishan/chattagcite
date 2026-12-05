"""The rows of ChatTagCite's tables, as frozen pydantic models that refuse unknown fields.

A tracking tag shows that a link passed through a chatbot's interface. It does not show who
added the link, or that any text was written by AI.

Every value is extracted by rule from Wikimedia's public data (the dumps and the APIs); no
language model produced any value, so the rows carry no per-row provenance label. No row holds
a person: no username, user id or IP address, and no title or page id of a page in the user
namespaces (2 and 3), whose title is a username.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

USER_NAMESPACES = frozenset({2, 3})
TAGS = frozenset(
    {
        "chatgpt",
        "openai",
        "copilot",
        "perplexity",
        "perplexity_ai",
        "gemini",
        "gemini_google",
        "claude",
        "copilot_microsoft",
    }
)
PLACEMENTS = frozenset({"first_param", "later_param", "fragment", "nested"})
WRAPPERS = frozenset({"none", "archive", "amp", "redirect"})


def link_id(wiki: str, page_id: int, url: str) -> str:
    """The first 16 hex digits of SHA-1 of ``wiki``, tab, ``page_id``, tab, ``url``."""
    return hashlib.sha1(f"{wiki}\t{page_id}\t{url}".encode()).hexdigest()[:16]


def _check_joined(value: str, allowed: frozenset[str], name: str) -> str:
    parts = value.split("|")
    bad = [p for p in parts if p not in allowed]
    if not value or bad:
        raise ValueError(f"{name} {value!r}: unknown {bad}")
    return value


class Row(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=False)


class _NoUserPage(Row):
    """A row that may never name a page in the user namespaces."""

    @model_validator(mode="after")
    def _no_user_page(self) -> _NoUserPage:
        ns = getattr(self, "namespace", None)
        named = getattr(self, "page_id", None) is not None or getattr(self, "title", "")
        if ns in USER_NAMESPACES and named:
            raise ValueError("a page in namespace 2 or 3 keeps no page id and no title")
        return self


class LinkSnapshot(_NoUserPage):
    """One tagged link on one page in one snapshot (the dump of the 1st of a month)."""

    snapshot: date
    wiki: str = Field(pattern=r"^[a-z_]+wiki$")
    page_id: int = Field(gt=0)
    namespace: int | None  # None: the page no longer exists, so its namespace is unknown
    title: str
    url: str = Field(min_length=3)
    host: str
    tag: str
    placement: str
    wrapper: str
    exact_case: bool
    el_id: int = Field(gt=0)
    page_exists: bool  # the page exists now; if not, its namespace may come from a page dump

    @model_validator(mode="after")
    def _values(self) -> LinkSnapshot:
        _check_joined(self.tag, TAGS, "tag")
        _check_joined(self.placement, PLACEMENTS, "placement")
        _check_joined(self.wrapper, WRAPPERS, "wrapper")
        if self.namespace in USER_NAMESPACES:
            raise ValueError("links on user pages are counted, never listed")
        return self


class Link(_NoUserPage):
    """One tagged link over its life in the snapshots (removal types come later)."""

    link_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    wiki: str = Field(pattern=r"^[a-z_]+wiki$")
    page_id: int = Field(gt=0)
    namespace: int | None
    title: str
    url: str
    host: str
    tag: str
    first_seen: date
    last_seen: date
    snapshots: int = Field(gt=0)
    in_first_snapshot: bool  # present in the wiki's first snapshot: it survived to it
    status: Literal["present", "gone"]
    page_exists: bool

    @model_validator(mode="after")
    def _values(self) -> Link:
        _check_joined(self.tag, TAGS, "tag")
        if self.last_seen < self.first_seen:
            raise ValueError("last_seen is before first_seen")
        if self.namespace in USER_NAMESPACES:
            raise ValueError("links on user pages are counted, never listed")
        if self.link_id != link_id(self.wiki, self.page_id, self.url):
            raise ValueError("link_id does not match wiki, page_id and url")
        return self


class Count(Row):
    """Tagged links of one tag in one edition, snapshot and namespace (2 and 3 included)."""

    snapshot: date
    wiki: str = Field(pattern=r"^[a-z_]+wiki$")
    tag: str
    namespace: int | None
    links: int = Field(ge=0)
    pages: int = Field(ge=0)
    hosts: int = Field(ge=0)
    new_links: int | None = Field(default=None, ge=0)  # None in the wiki's first snapshot
    removed_links: int | None = Field(default=None, ge=0)
    all_links: int = Field(ge=0)  # every row of the edition's externallinks table

    @model_validator(mode="after")
    def _values(self) -> Count:
        if self.tag not in TAGS:
            raise ValueError(f"tag {self.tag!r} unknown")
        if self.pages > self.links or self.hosts > self.links:
            raise ValueError("pages and hosts cannot exceed links")
        return self


class EnwikiFilterAddition(_NoUserPage):
    """A tagged link added by an English revision that edit filter 1346 caught."""

    rev_id: int | None = Field(gt=0)  # None on a user page
    timestamp: datetime
    page_id: int | None = Field(gt=0)  # None on a user page
    namespace: int
    title: str
    created_page: bool
    url: str
    host: str
    tag: str
    placement: str
    wrapper: str
    filter_action: Literal["log_only", "tag", "unknown"]
    in_change_tag: bool

    @model_validator(mode="after")
    def _values(self) -> EnwikiFilterAddition:
        _check_joined(self.tag, TAGS, "tag")
        if self.namespace in USER_NAMESPACES and self.rev_id is not None:
            raise ValueError("a revision on a user page keeps no revision id")
        return self


class Regime(Row):
    """A dated change in how a chatbot tags its links, with its source."""

    regime_id: str = Field(pattern=r"^[a-z0-9_]+$")
    chatbot: str
    tag: str
    start: date | None
    end: date | None
    change: str
    source_url: str = Field(pattern=r"^https://")
    source_title: str
    source_kind: Literal["primary", "secondary"]
    note: str = ""


class Snapshot(Row):
    """One edition's file in one run: where it came from and what it held."""

    snapshot: date
    wiki: str = Field(pattern=r"^[a-z_]+wiki$")
    file_url: str = Field(pattern=r"^https://dumps\.wikimedia\.org/")
    file_bytes: int = Field(ge=0)
    file_sha1: str = Field(pattern=r"^[0-9a-f]{40}$")
    sha1_ok: bool
    dump_completed_at: datetime | None
    rows_total: int = Field(ge=0)
    rows_tagged: int = Field(ge=0)
    streamed_on: Literal["mac", "actions"]


TABLES: dict[str, type[Row]] = {
    "link_snapshots": LinkSnapshot,
    "links": Link,
    "counts": Count,
    "enwiki_filter_additions": EnwikiFilterAddition,
    "regimes": Regime,
    "snapshots": Snapshot,
}

KEYS: dict[str, tuple[str, ...]] = {
    "link_snapshots": ("snapshot", "wiki", "page_id", "url"),
    "links": ("link_id",),
    "counts": ("snapshot", "wiki", "tag", "namespace"),
    "enwiki_filter_additions": ("rev_id", "timestamp", "url", "namespace"),
    "regimes": ("regime_id",),
    "snapshots": ("snapshot", "wiki"),
}

#: Column names that would hold a person; no table may have one.
FORBIDDEN_COLUMNS = frozenset(
    {"user", "user_id", "username", "user_name", "actor", "ip", "performer", "comment"}
)
