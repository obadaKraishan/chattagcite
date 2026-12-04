"""Russian Wikipedia: is there a rule that blocks or strips the chatbot tags? Read only.

    python scripts/s2_ruwiki.py --since ISO-TIME [--per-minute 60]

Reads ruwiki's edit filters (public fields; a private filter's pattern is not shown to anyone
outside its maintainers), its spam blacklist and whitelist, its blocked-domains list, Meta's
global spam blacklist, and searches the project and MediaWiki namespaces for the tags. Page text
is searched in memory; only counts, page titles outside the user namespaces, filter ids and
descriptions, and the matching blacklist rules are written. No user name is requested or kept.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from chattagcite.http import Client, Limits

RU = "ru.wikipedia.org"
META = "meta.wikimedia.org"
OUT = Path("data/interim/s2/ruwiki.json")
NEEDLE = re.compile(r"utm_|utm\\?_source|chatgpt|openai|copilot|perplexity|gemini", re.I)
AI_WORDS = re.compile(r"\bИИ\b|нейросет|chatgpt|openai|llm|\bAI\b|utm|искусственн", re.I)
LISTS = [
    (RU, "MediaWiki:Spam-blacklist"),
    (RU, "MediaWiki:Spam-whitelist"),
    (RU, "MediaWiki:BlockedExternalDomains.json"),
    (META, "Spam blacklist"),
]
SEARCHES = [
    'insource:"utm_source=chatgpt.com"',
    'insource:"utm_source=openai"',
    'insource:"utm_source"',
    "chatgpt.com",
]
#: Project (4), its talk (5), MediaWiki (8): their titles are not usernames.
LISTED_NS = "4|5|8"
#: User namespaces: counted only.
COUNTED_NS = "2|3"


def page_text(client: Client, host: str, title: str) -> tuple[str | None, int | None]:
    data = client.action(
        host,
        {"prop": "revisions", "titles": title, "rvprop": "ids|content", "rvslots": "main"},
    )
    page = data["query"]["pages"][0]
    if page.get("missing"):
        return None, None
    rev = page["revisions"][0]
    return rev["slots"]["main"].get("content", ""), rev["revid"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True)
    ap.add_argument("--per-minute", type=float, default=60)
    args = ap.parse_args()
    client = Client(
        "data/usage_log.csv",
        limits=Limits(max_calls=40_000, kinds=("action",)),
        since=args.since,
        min_interval=60.0 / args.per_minute,
        respect_quiet=True,
    )
    out: dict = {}

    filters = []
    params = {
        "list": "abusefilters",
        "abflimit": "max",
        "abfprop": "id|description|pattern|actions|hits|status|private",
    }
    while True:
        data = client.action(RU, params)
        filters += data["query"]["abusefilters"]
        if "continue" not in data:
            break
        params = {**params, **data["continue"]}

    def is_private(f: dict) -> bool:
        return bool(f.get("private") or f.get("protected"))

    pattern_hits = [
        {k: f.get(k) for k in ("id", "description", "actions", "hits", "enabled", "deleted")}
        for f in filters
        if f.get("pattern") and NEEDLE.search(f["pattern"])
    ]
    described = [
        {k: f.get(k) for k in ("id", "description", "actions", "hits", "enabled", "private")}
        for f in filters
        if AI_WORDS.search(f.get("description", ""))
    ]
    out["edit_filters"] = {
        "total": len(filters),
        "public": sum(1 for f in filters if not is_private(f)),
        "private": sum(1 for f in filters if is_private(f)),
        "enabled": sum(1 for f in filters if f.get("enabled")),
        "public_pattern_mentions_tag": pattern_hits,
        "description_mentions_ai_or_utm": described,
        "url": "https://ru.wikipedia.org/wiki/Special:AbuseFilter",
    }

    lists = []
    for host, title in LISTS:
        text, revid = page_text(client, host, title)
        rules = (
            [] if text is None else [ln.strip() for ln in text.splitlines() if NEEDLE.search(ln)]
        )
        lists.append(
            {
                "host": host,
                "title": title,
                "exists": text is not None,
                "revid": revid,
                "lines": None if text is None else len(text.splitlines()),
                "matching_rules": rules[:50],
                "matching_count": len(rules),
                "url": f"https://{host}/wiki/{title.replace(' ', '_')}",
            }
        )
    out["lists"] = lists

    searches = []
    for query in SEARCHES:
        for ns, listed in ((LISTED_NS, True), (COUNTED_NS, False), ("0", False)):
            data = client.action(
                RU,
                {
                    "list": "search",
                    "srsearch": query,
                    "srnamespace": ns,
                    "srlimit": "50" if listed else "1",
                    "srinfo": "totalhits",
                    "srprop": "",
                },
            )
            hits = data["query"]["searchinfo"]["totalhits"]
            titles = [p["title"] for p in data["query"]["search"]] if listed else []
            searches.append({"query": query, "namespaces": ns, "totalhits": hits, "titles": titles})
    out["searches"] = searches
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in out["edit_filters"].items()}, ensure_ascii=False)[:3000])
    for item in lists:
        print(
            item["title"],
            item["exists"],
            item["lines"],
            item["matching_count"],
            item["matching_rules"][:10],
        )
    for s in searches:
        print(s["query"], s["namespaces"], s["totalhits"], s["titles"][:15])
    return 0


if __name__ == "__main__":
    sys.exit(main())
