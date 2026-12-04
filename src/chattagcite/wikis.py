"""Wikipedia editions from the site matrix, and tag counts from CirrusSearch.

The search count is the number of articles (namespace 0) whose source holds a tag, as the
search index sees it: one article counts once, however many tagged links it has.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from chattagcite.http import Client


@dataclass(frozen=True)
class Edition:
    """One Wikipedia language edition."""

    dbname: str
    code: str
    host: str
    closed: bool


def editions(client: Client) -> list[Edition]:
    """Every Wikipedia edition in the site matrix, open and closed, sorted by dbname."""
    data = client.action(
        "meta.wikimedia.org",
        {
            "action": "sitematrix",
            "smtype": "language",
            "smlimit": "max",
            "smsiteprop": "url|dbname|code",
        },
    )
    return parse_sitematrix(data)


def parse_sitematrix(data: dict[str, Any]) -> list[Edition]:
    out = []
    matrix = data["sitematrix"]
    for key, lang in matrix.items():
        if key == "count" or not isinstance(lang, dict):
            continue
        for site in lang.get("site", []):
            if site.get("code") != "wiki":
                continue
            out.append(
                Edition(
                    dbname=site["dbname"],
                    code=lang.get("code", ""),
                    host=urlsplit(site["url"]).netloc,
                    closed=bool(site.get("closed", False)),
                )
            )
    return sorted(out, key=lambda e: e.dbname)


@dataclass(frozen=True)
class SearchCount:
    """The total hits of one search, and any warning the API gave."""

    dbname: str
    query: str
    totalhits: int | None
    warning: str


def search_count(client: Client, host: str, dbname: str, query: str) -> SearchCount:
    """One CirrusSearch query in the article namespace, reading the total hits only."""
    data = client.action(
        host,
        {
            "list": "search",
            "srsearch": query,
            "srnamespace": "0",
            "srlimit": "1",
            "srinfo": "totalhits",
            "srprop": "",
            "srsort": "none",
        },
    )
    warning = ""
    if "warnings" in data:
        warning = str(data["warnings"])[:300]
    info = data.get("query", {}).get("searchinfo", {})
    return SearchCount(dbname, query, info.get("totalhits"), warning)
