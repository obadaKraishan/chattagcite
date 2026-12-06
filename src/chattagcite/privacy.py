"""Links whose target is a user page, and how to keep their usernames out of every file.

A tagged link can point at a wiki page itself, and when that page is in a user namespace (2 or
3) its URL holds a username: ``https://en.wikipedia.org/wiki/User:Name?utm_source=chatgpt.com``.
Such a link is counted, never listed, like a link on a user page. In raw files its URL is
redacted: the title after the namespace becomes ``[redacted]``, and the host, the namespace and
the query (where the tag sits) are kept.

The names of the user namespaces differ by wiki (``Участник``, ``Usuaria discusión``...), so
they come from each wiki's ``siteinfo`` (namespaces, gender forms and aliases). A Wikimedia
wiki host whose names are not known is an error, not a pass: the check fails closed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import unquote, urlsplit

REDACTED = "[redacted]"
#: Hosts of Wikimedia wikis (pages under /wiki/ or /w/index.php). upload.wikimedia.org is not one.
WIKI_HOST = re.compile(
    r"^(?P<lang>[a-z0-9-]+\.)?(?:m\.)?(?P<site>wikipedia|wiktionary|wikiquote|wikibooks|"
    r"wikisource|wikinews|wikiversity|wikivoyage|wikimedia|wikidata|mediawiki|wikifunctions)"
    r"\.org$"
)
NOT_WIKIS = frozenset({"upload.wikimedia.org", "dumps.wikimedia.org", "stream.wikimedia.org"})
#: Every wiki knows the canonical names, whatever its language.
CANONICAL = ("User", "User talk")


class UnknownNamespaces(KeyError):
    """A Wikimedia wiki's user-namespace names are needed and not known."""


def wiki_host(host: str) -> str | None:
    """The wiki a host serves (mobile hosts mapped to the desktop one), or None if not a wiki."""
    host = (host or "").lower().rstrip(".")
    if host in NOT_WIKIS:
        return None
    m = WIKI_HOST.match(host)
    if not m:
        return None
    return host.replace(".m.", ".") if ".m." in host else host


def _norm(name: str) -> str:
    return re.sub(r"[\s_]+", " ", name).strip().casefold()


def names_by_host(raw: Mapping[str, Iterable[str]]) -> dict[str, frozenset[str]]:
    """Normalized user-namespace names per host, the canonical ones added."""
    return {h: frozenset(_norm(n) for n in (*names, *CANONICAL)) for h, names in raw.items()}


def _title_part(url: str) -> tuple[str, int, int] | None:
    """The raw title of a wiki page URL, with its start and end in the URL; None if none."""
    parts = urlsplit(url)
    base = len(parts.scheme) + 3 + len(parts.netloc) if parts.scheme else 2 + len(parts.netloc)
    if parts.path.startswith("/wiki/"):
        start = base + len("/wiki/")
        return parts.path[len("/wiki/") :], start, base + len(parts.path)
    if parts.path in ("/w/index.php", "/index.php"):
        m = re.search(r"(?:^|&)title=([^&#]*)", parts.query)
        if m:
            qstart = url.find("?", base) + 1
            return m.group(1), qstart + m.start(1), qstart + m.end(1)
    return None


def is_user_page_url(url: str, names: Mapping[str, frozenset[str]]) -> bool:
    """Whether the URL is a page in a user namespace of a Wikimedia wiki.

    Raises ``UnknownNamespaces`` for a wiki whose names are not in ``names`` when the title has
    a namespace-like prefix: the caller must fetch them, not guess.
    """
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return False
    wiki = wiki_host(host)
    if wiki is None:
        return False
    got = _title_part(url)
    if got is None:
        return False
    title = unquote(got[0])
    if ":" not in title:
        return False
    prefix = _norm(title.split(":", 1)[0])
    if wiki not in names:
        if prefix in {_norm(n) for n in CANONICAL}:
            return True
        raise UnknownNamespaces(wiki)
    return prefix in names[wiki]


def redact(url: str) -> str:
    """The URL with the title after the namespace prefix replaced by ``[redacted]``."""
    got = _title_part(url)
    if got is None:  # pragma: no cover - only called on user-page URLs
        return url
    raw, start, end = got
    decoded = unquote(raw)
    prefix = decoded.split(":", 1)[0]
    return f"{url[:start]}{prefix}:{REDACTED}{url[end:]}"


#: Wikitext links, HTML anchors and URLs to a user page or to an account's contributions, in
#: English (the display text of such a link is often the name itself, so it goes too).
_USER_TARGET = r"(?:User|User[ _]talk)\s*:|Special\s*:\s*Contributions/"
_USER_ANCHOR = re.compile(
    r"<a\b[^>]*href=[\"'][^\"']*/wiki/(?:" + _USER_TARGET + r")[^>]*>.*?</a>", re.I | re.S
)
_USER_WIKILINK = re.compile(r"\[\[\s*(" + _USER_TARGET + r")(?!\[redacted\]\]\])[^\]]*\]\]", re.I)
_USER_URL = re.compile(r"(/wiki/(?:" + _USER_TARGET + r"))(?!\[redacted\])[^\s\"'<>|\]#?&]*", re.I)


def redact_user_links(text: str) -> str:
    """English wikitext or HTML with every link to a user page or to an account's
    contributions cut to ``[redacted]``, display text included (edit-tag descriptions and
    names link to them)."""
    text = _USER_ANCHOR.sub(REDACTED, text)
    text = _USER_WIKILINK.sub(lambda m: "[[" + m.group(1) + REDACTED + "]]", text)
    return _USER_URL.sub(lambda m: m.group(1) + REDACTED, text)


def wiki_hosts_in(urls: Iterable[str]) -> set[str]:
    """The Wikimedia wiki hosts among ``urls`` whose titles have a namespace-like prefix."""
    out = set()
    for url in urls:
        try:
            wiki = wiki_host(urlsplit(url).hostname or "")
        except ValueError:
            continue
        if wiki is None:
            continue
        got = _title_part(url)
        if got and ":" in unquote(got[0]):
            out.add(wiki)
    return out


def load_names(path: Any) -> dict[str, frozenset[str]]:
    """Read ``{"user_namespaces": {host: [names]}}`` written from each wiki's siteinfo."""
    import json
    from pathlib import Path

    p = Path(path)
    if not p.exists():
        return names_by_host({})
    return names_by_host(json.loads(p.read_text(encoding="utf-8"))["user_namespaces"])
