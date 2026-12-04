"""Read one documentation page through the logged client, for citing sources.

Two forms:

    python -m chattagcite.fetch URL --out FILE
        saves the page; HTML is turned into plain text (links kept as ``[text](href)``).

    python -m chattagcite.fetch --wiki www.mediawiki.org --title "Manual:Externallinks table" \
        --out FILE [--oldid N]
        saves the current (or the given) revision's source with its revision id and time,
        so a quote can be pinned to a revision.

The output goes where ``--out`` says (a scratch folder, never the repository). Use it for
documentation, policy and news pages, not for article text.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar

from chattagcite.http import default_client


class _Text(HTMLParser):
    """A small HTML-to-text converter that keeps link targets."""

    SKIP: ClassVar[set[str]] = {"script", "style", "noscript", "svg", "head"}
    BLOCK: ClassVar[set[str]] = {
        "p",
        "div",
        "br",
        "li",
        "tr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "pre",
        "table",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.href: list[str | None] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")
        if tag == "a":
            self.href.append(dict(attrs).get("href"))
            self.out.append("[")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.out.append("\n")
        if tag == "a" and self.href:
            href = self.href.pop()
            self.out.append(f"]({href})" if href else "]")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.out.append(data)


def html_to_text(page: str) -> str:
    parser = _Text()
    parser.feed(page)
    text = html.unescape("".join(parser.out))
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip() + "\n"


def wiki_source(host: str, title: str, oldid: int | None = None) -> str:
    client = default_client()
    params = {
        "prop": "revisions",
        "rvprop": "ids|timestamp|content",
        "rvslots": "main",
    }
    if oldid:
        params["revids"] = str(oldid)
    else:
        params["titles"] = title
    data = client.action(host, params)
    page = data["query"]["pages"][0]
    if page.get("missing"):
        return f"missing: {title}\n"
    rev = page["revisions"][0]
    content = rev["slots"]["main"].get("content", "")
    header = (
        f"title: {page['title']}\nhost: {host}\npageid: {page['pageid']}\n"
        f"revid: {rev['revid']}\ntimestamp: {rev['timestamp']}\n\n"
    )
    return header + content


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("url", nargs="?")
    ap.add_argument("--wiki")
    ap.add_argument("--title")
    ap.add_argument("--oldid", type=int)
    ap.add_argument("--out", required=True)
    ap.add_argument("--raw", action="store_true", help="keep HTML as it came")
    args = ap.parse_args(argv)
    if args.wiki:
        text = wiki_source(args.wiki, args.title or "", args.oldid)
    elif args.url:
        status, body, headers = default_client().fetch(args.url)
        page = body.decode("utf-8", errors="replace")
        ctype = headers.get("Content-Type") or ""
        text = page if args.raw or "html" not in ctype else html_to_text(page)
        text = f"url: {args.url}\nstatus: {status}\n\n{text}"
    else:
        ap.error("give a URL, or --wiki and --title")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text, encoding="utf-8")
    print(f"saved {len(text):,} characters to {args.out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
