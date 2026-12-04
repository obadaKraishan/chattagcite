"""The chatbot tracking tags, and how to find them in a URL.

A tag is a trace, not an accusation: it shows that a link passed through a chatbot's
interface. It does not show who added the link, or that any text was written by AI.

The three core tags are tracked in every edition. The probes come from documented lists
(Meta-Wiki's "Cite Unseen/sources/aiReferred", revision 30041982) and are checked in the
largest editions only. No parameter here is guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Tag:
    """One tracking tag: ``param=value``, the chatbot it comes from, and its role."""

    key: str
    param: str
    value: str
    chatbot: str
    core: bool

    @property
    def text(self) -> str:
        return f"{self.param}={self.value}"

    @property
    def search_phrase(self) -> str:
        """The CirrusSearch phrase query for this tag."""
        return f'insource:"{self.text}"'


CORE = (
    Tag("chatgpt", "utm_source", "chatgpt.com", "ChatGPT", True),
    Tag("openai", "utm_source", "openai", "ChatGPT", True),
    Tag("copilot", "utm_source", "copilot.com", "Copilot", True),
)

PROBES = (
    Tag("perplexity", "utm_source", "perplexity", "Perplexity", False),
    Tag("perplexity_ai", "utm_source", "perplexity.ai", "Perplexity", False),
    Tag("gemini", "utm_source", "gemini", "Gemini", False),
    Tag("gemini_google", "utm_source", "gemini.google.com", "Gemini", False),
    Tag("claude", "utm_source", "claude.ai", "Claude", False),
    Tag("copilot_microsoft", "utm_source", "copilot.microsoft.com", "Copilot", False),
)

ALL = CORE + PROBES
BY_KEY = {t.key: t for t in ALL}

# Where a tag may start: after "?", "&", ";" or "#", or their percent-encoded forms when
# the tagged URL sits inside another URL (an archive copy, a redirect).
_BEFORE = r"(?:(?<=[?&;#])|%3[Ff]|%26|%23)"
_EQUALS = r"(?:=|%3[Dd])"
# A value ends where the next character cannot continue it.
_AFTER = r"(?![A-Za-z0-9._\-])"


def _tag_regex(tags: tuple[Tag, ...]) -> re.Pattern[str]:
    values = "|".join(re.escape(t.value) for t in sorted(tags, key=lambda t: -len(t.value)))
    return re.compile(rf"(?i){_BEFORE}(utm_source){_EQUALS}({values}){_AFTER}")


TAG_RE = _tag_regex(ALL)
CORE_RE = _tag_regex(CORE)
#: A cheap first filter for raw bytes: any utm_source with a known chatbot value.
PREFILTER = re.compile(
    rb"(?i)utm_source(?:=|%3d)(?:" + b"|".join(re.escape(t.value.encode()) for t in ALL) + rb")"
)

ARCHIVE_HOSTS = (
    "web.archive.org",
    "archive.org",
    "archive.today",
    "archive.ph",
    "archive.is",
    "archive.li",
    "archive.md",
    "archive.vn",
    "webcitation.org",
    "ghostarchive.org",
    "archive-it.org",
)
REDIRECT_HOSTS = ("google.com", "l.facebook.com", "lm.facebook.com", "t.co", "bing.com")


@dataclass(frozen=True)
class Match:
    """A tag found in a URL."""

    tag: str
    exact_case: bool
    placement: str  # first_param | later_param | fragment | nested
    wrapper: str  # none | archive | amp | redirect


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _wrapper(url: str, start: int, nested: bool) -> str:
    host = _host(url)
    if any(host == h or host.endswith("." + h) for h in ARCHIVE_HOSTS):
        return "archive"
    if host.endswith("cdn.ampproject.org") or "/amp/" in url[:start].lower():
        return "amp"
    if host.startswith("amp.") or url[:start].lower().rstrip("?&").endswith("/amp"):
        return "amp"
    if nested and any(host == h or host.endswith("." + h) for h in REDIRECT_HOSTS):
        return "redirect"
    return "none"


def find(url: str, core_only: bool = False) -> list[Match]:
    """All tags in ``url``, in order. Case is ignored; ``exact_case`` says if it was lower."""
    regex = CORE_RE if core_only else TAG_RE
    out = []
    lowered = {t.value.lower(): t for t in ALL}
    for m in regex.finditer(url):
        tag = lowered[m.group(2).lower()]
        start = m.start()
        prefix = url[max(0, start - 3) : start]
        nested = url[start] == "%" or prefix.endswith(("%3F", "%3f", "%26", "%23"))
        nested = nested or "%3d" in m.group(0).lower()
        before = url[:start]
        if nested:
            placement = "nested"
        elif "#" in before:
            placement = "fragment"
        elif before.endswith("?"):
            placement = "first_param"
        else:
            placement = "later_param"
        exact = m.group(1) == "utm_source" and m.group(2) == tag.value
        out.append(Match(tag.key, exact, placement, _wrapper(url, start, nested)))
    return out


_VALUES = "|".join(re.escape(t.value) for t in sorted(ALL, key=lambda t: -len(t.value)))
_STRIP = re.compile(rf"(?i)([?&;])utm_source=(?:{_VALUES}){_AFTER}([&;])?")


def strip_tag(url: str) -> str:
    """The URL with every known tag removed (to tell a stripped tag from a removed link)."""

    def repl(m: re.Match[str]) -> str:
        sep, nxt = m.group(1), m.group(2)
        if sep == "?":
            return "?" if nxt else ""
        return sep if nxt else ""

    return _STRIP.sub(repl, url)
