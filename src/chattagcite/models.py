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
#: How a link left a page (the seven removal types).
RemovalType = Literal[
    "tag_stripped",
    "revert",
    "citation_removed",
    "section_removed",
    "article_redirected",
    "article_deleted",
    "unknown",
]
#: What the history search found for a link's adding revision.
AddStatus = Literal[
    "found",
    "created_with_link",
    "filter_route",
    "not_in_source",
    "added_before_earliest",
    "hidden_text",
    "no_revisions",
    "add_rev_not_listed",
    "page_missing",
]
RemoveStatus = Literal[
    "found", "still_in_source", "no_revision_after", "hidden_text", "page_missing", "skipped"
]
#: Whether the removing edit's account was in a bot group (the edition's or the global one) when
#: the groups were read: yes, no, or unknown (a hidden user, a revision that cannot be read).
#: Only the answer is kept, never the account.
BotMark = Literal["yes", "no", "unknown"]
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
    namespace: int  # rows whose namespace is unknown are counted, never listed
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
    """One tagged link over its life: the snapshots that hold it, the revisions that added and
    removed it, how it was removed, and the page's readers meanwhile."""

    link_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    wiki: str = Field(pattern=r"^[a-z_]+wiki$")
    page_id: int = Field(gt=0)
    namespace: int
    title: str
    url: str
    host: str
    tag: str
    first_seen: date
    last_seen: date
    snapshots: int = Field(gt=0)
    #: In the edition's first snapshot: it was added earlier and survived to it, so its adding
    #: date is real but links added then and removed before the first snapshot are missing.
    survived_to_first_snapshot: bool
    status: Literal["present", "gone"]
    page_exists: bool
    add_status: AddStatus | None = None  # None: not searched (outside the article namespace)
    added_rev_id: int | None = Field(default=None, gt=0)
    added_at: datetime | None = None
    #: The adding date is before the tag existed (its first regime, or 2024 when the regimes
    #: give no start): an error to look into, not a finding.
    added_before_tag: bool | None = None
    remove_status: RemoveStatus | None = None
    removed_rev_id: int | None = Field(default=None, gt=0)
    removed_at: datetime | None = None
    removal_type: RemovalType | None = None
    removed_by_bot: BotMark | None = None
    views_while_present: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _values(self) -> Link:
        _check_joined(self.tag, TAGS, "tag")
        if self.last_seen < self.first_seen:
            raise ValueError("last_seen is before first_seen")
        if self.namespace in USER_NAMESPACES:
            raise ValueError("links on user pages are counted, never listed")
        if self.link_id != link_id(self.wiki, self.page_id, self.url):
            raise ValueError("link_id does not match wiki, page_id and url")
        if (self.added_rev_id is None) != (self.added_at is None):
            raise ValueError("added_rev_id and added_at go together")
        if (self.removed_rev_id is None) != (self.removed_at is None):
            raise ValueError("removed_rev_id and removed_at go together")
        if self.status == "present" and (self.removal_type or self.removed_rev_id):
            raise ValueError("a present link has no removal")
        if self.added_at and self.removed_at and self.removed_at < self.added_at:
            raise ValueError("removed_at is before added_at")
        if self.removed_rev_id is not None and self.removal_type is None:
            raise ValueError("a found removal has a type")
        if self.removed_by_bot is not None and self.removed_rev_id is None:
            raise ValueError("removed_by_bot needs a removing revision")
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
    #: A snapshot holds the same page and URL (an article link that no snapshot holds had its
    #: removal searched for).
    reached_snapshot: bool | None = None
    added_before_tag: bool | None = None  # the revision is older than its tag (an error)
    remove_status: RemoveStatus | None = None
    removed_rev_id: int | None = Field(default=None, gt=0)
    removed_at: datetime | None = None
    removal_type: RemovalType | None = None
    removed_by_bot: BotMark | None = None

    @model_validator(mode="after")
    def _values(self) -> EnwikiFilterAddition:
        _check_joined(self.tag, TAGS, "tag")
        if self.namespace in USER_NAMESPACES and self.rev_id is not None:
            raise ValueError("a revision on a user page keeps no revision id")
        if self.namespace in USER_NAMESPACES and self.removed_rev_id is not None:
            raise ValueError("a revision on a user page keeps no revision id")
        if (self.removed_rev_id is None) != (self.removed_at is None):
            raise ValueError("removed_rev_id and removed_at go together")
        if self.removed_by_bot is not None and self.removed_rev_id is None:
            raise ValueError("removed_by_bot needs a removing revision")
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


class EditionRule(Row):
    """A public rule of one edition that marks or blocks links carrying a chatbot's tag: an
    edit filter whose pattern mentions a tag, or a spam-list rule. Read only; no abuse-log row
    and no account is kept."""

    wiki: str = Field(pattern=r"^[a-z_]+wiki$")
    rule_kind: Literal["edit_filter", "spam_blacklist", "spam_whitelist", "global_spam_blacklist"]
    rule_id: str
    description: str  # as written: the filter's description, or the list rule itself
    actions: str  # the filter's actions joined by "|" (log_only when none), or block / allow
    enabled: bool
    last_edit: datetime | None
    mentions: str  # the tag words the pattern or rule mentions, joined by "|"
    tag_in_pattern: bool | None  # it names a tag's own text (utm_source, chatgpt.com...)
    matched_by: Literal["pattern", "description", "rule"]
    hits: int | None = Field(default=None, ge=0)
    url: str = Field(pattern=r"^https://")
    read_on: date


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
    "edition_rules": EditionRule,
}

KEYS: dict[str, tuple[str, ...]] = {
    "link_snapshots": ("snapshot", "wiki", "page_id", "url"),
    "links": ("link_id",),
    "counts": ("snapshot", "wiki", "tag", "namespace"),
    "enwiki_filter_additions": ("rev_id", "timestamp", "url", "namespace"),
    "regimes": ("regime_id",),
    "snapshots": ("snapshot", "wiki"),
    "edition_rules": ("wiki", "rule_kind", "rule_id"),
}

#: Column names that would hold a person; no table may have one.
FORBIDDEN_COLUMNS = frozenset(
    {"user", "user_id", "username", "user_name", "actor", "ip", "performer", "comment"}
)
