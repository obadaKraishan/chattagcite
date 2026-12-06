"""Bot approvals that mention tracking parameters, in the project pages of the 20 editions with
the most tagged links: is there a bot that strips ``utm_`` parameters?

    python scripts/s4_bot_pages.py

Each edition's project namespace (4) is searched for ``utm_source`` and for ``utm`` (CirrusSearch,
text, 50 hits each, with the page's last edit time). A hit is kept, as its title and its last
edit day, only when it is a bot page (its title names a bot in the edition's language) and the
account its title names is in the edition's bot group: a bot may be named, it is software, not a
person (decision 10). Every other hit is counted, never listed, since a project page's title can
name a person. Writes data/interim/s4/results/bot_pages.json.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

from chattagcite.http import Client, Limits, now_utc

LOG = Path("data/usage_log.csv")
OUT = Path("data/interim/s4/results")
RULES = Path("data/interim/s3/edition_rules_summary.json")
QUERIES = ("utm_source", "utm")
#: Words for "bot" in the editions' languages (a title holding one is a bot page).
BOT_WORDS = re.compile(
    r"bot|бот|ボット|机器人|機器人|ربات|بوت|בוט|봇|robot|botu|bota", re.IGNORECASE
)
#: Where an approval page names its account: the last part of the title, after the last "/".
SUBPAGE = re.compile(r"/([^/]+)$")
#: A last part that names no account: an archive, a number or a date.
ARCHIVE = re.compile(
    r"^(archive|archiv|архив|アーカイブ|存档|存檔|ארכיון|بایگانی|أرشيف)?\s*[\d\s.\-/]+$|^archive",
    re.I,
)


def host_of(wiki: str) -> str:
    return f"{wiki[:-4].replace('_', '-')}.wikipedia.org"


def main() -> int:
    editions = json.loads(RULES.read_text(encoding="utf-8"))["editions"]
    c = Client(
        LOG, limits=Limits(max_calls=200, kinds=("action",)), since=now_utc(), min_interval=1.0
    )
    kept: list[dict] = []
    counted: Counter = Counter()
    hits_by_edition: Counter = Counter()
    for wiki in editions:
        host = host_of(wiki)
        seen: dict[str, str] = {}
        for q in QUERIES:
            data = c.action(
                host,
                {
                    "list": "search",
                    "srsearch": q,
                    "srnamespace": 4,
                    "srlimit": 50,
                    "srprop": "timestamp",
                    "srwhat": "text",
                },
            )
            for h in data.get("query", {}).get("search", []):
                seen[h["title"]] = h.get("timestamp", "")[:10]
        hits_by_edition[wiki] = len(seen)
        for title, day in sorted(seen.items()):
            if not BOT_WORDS.search(title):
                counted["not_a_bot_page"] += 1
                continue
            m = SUBPAGE.search(title)
            last = m.group(1).strip() if m else ""
            if not last or ARCHIVE.match(last):  # the page itself, or an archive: no account
                kept.append({"wiki": wiki, "title": title, "last_edit": day, "names_bot": False})
                continue
            account = re.sub(r"\s+\d+$", "", last)  # "SomeBot 2": the second request
            got = c.action(
                host, {"list": "allusers", "augroup": "bot", "aufrom": account, "auto": account}
            )
            if got.get("query", {}).get("allusers"):
                kept.append({"wiki": wiki, "title": title, "last_edit": day, "names_bot": True})
            else:  # a subpage that may name a person: counted, never listed
                counted["subpage_not_a_bot_account"] += 1
    out = {
        "editions": len(editions),
        "queries": list(QUERIES),
        "hits_by_edition": dict(hits_by_edition.most_common()),
        "bot_pages_kept": kept,
        "counted_not_listed": dict(counted),
        "calls": c.used()[0],
        "read_on": now_utc()[:10],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "bot_pages.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in out.items() if k != "bot_pages_kept"}, indent=1))
    print(f"bot pages kept: {len(kept)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
