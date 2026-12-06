"""Per edition, the public rules that mark or block the chatbot tags. Read only.

    python scripts/s3_edition_rules.py [--top 20] [--extra dewiki ...]

For the editions with the most tagged links (all namespaces, newest snapshot), and any named
with ``--extra``, it reads:

- the edit filters: every filter's public fields (id, description, actions, status, last edit
  time); a public filter's pattern is read in memory and the filter is kept when the pattern
  mentions a tag (``utm_source``, ``chatgpt``, ``copilot``...). A private filter's pattern is
  not shown outside its maintainers: such filters are counted when their description mentions
  AI or the tags, never listed;
- the spam blacklist and whitelist: the lines (rules only, comments dropped) that mention the
  tags; rules that only name a chatbot's own domain block links to that site, not tagged links,
  and are counted;
- the blocked-domains list (domains only; its notes and the accounts that added each domain are
  never read into the output): domains of chatbots are counted;
- once, Meta's global spam blacklist.

No abuse-log row is read and no user field is requested. Writes
data/interim/s3/edition_rules.jsonl (the rows) and edition_rules_summary.json.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from chattagcite.http import ApiError, Client, Limits, exit_cleanly_on_term, now_utc
from chattagcite.tables import read

OUT = Path("data/interim/s3")
EDITIONS = Path("data/interim/s1/editions.csv")
#: The batch's start and its Action API budget, counted from there (the monthly job passes the
#: month's start and budget; by hand, from now).
SINCE = os.environ.get("CHATTAGCITE_SINCE", "")
BUDGET = int(os.environ.get("CHATTAGCITE_BUDGET", "150000"))
META = "meta.wikimedia.org"
#: A pattern or list line that mentions a tag (or the chatbot value the tag carries).
TAG_WORDS = re.compile(
    r"utm_?source|chatgpt|copilot\\?\.com|copilot|perplexity|utm_?medium|oaicite", re.I
)
TOKENS = ("utm_source", "chatgpt", "copilot", "openai", "perplexity", "gemini", "oaicite")
AI_WORDS = re.compile(
    r"\bAI\b|\bKI\b|\bIA\b|\bИИ\b|LLM|chatgpt|openai|copilot|utm|нейросет|künstlich|"
    r"artificial|artificielle|artificial|генер",
    re.I,
)
#: A tag's own text: the parameter, or a value it carries as a host name.
TAG_VALUE = re.compile(r"utm_?source|chatgpt\\?\.com|copilot\\?\.com", re.I)
#: A list rule that reaches the query string (where the tag sits), not only a host name.
QUERY_RULE = re.compile(r"utm|source\\?=|\\\?", re.I)
CHATBOT_DOMAIN = re.compile(r"chatgpt|openai|copilot|perplexity|gemini\.google|claude\.ai", re.I)
FIELDS = "id|description|pattern|actions|hits|status|private|lastedittime"


def hosts() -> dict[str, str]:
    import csv

    with EDITIONS.open(newline="", encoding="utf-8") as fh:
        return {r["dbname"]: r["host"] for r in csv.DictReader(fh)}


def top_editions(n: int) -> list[str]:
    counts = read(Path("data/interim/tables/counts.parquet"))
    newest = max(c["snapshot"] for c in counts)
    tot: Counter = Counter()
    for c in counts:
        if c["snapshot"] == newest:
            tot[c["wiki"]] += c["links"]
    return [w for w, _ in tot.most_common(n)]


def mentions(text: str) -> str:
    low = text.lower()
    return "|".join(t for t in TOKENS if t.replace("_", "") in low.replace("_", ""))


def filters(client: Client, host: str) -> tuple[list[dict] | None, bool]:
    """Every filter's public fields (None when the edition shows its filters only to registered
    users); and whether patterns could be read."""
    fields = FIELDS
    out: list[dict] = []
    params = {"list": "abusefilters", "abflimit": "max", "abfprop": fields}
    while True:
        try:
            data = client.action(host, params)
        except ApiError as exc:
            if exc.code != "permissiondenied":
                raise
            if "pattern" not in params["abfprop"]:
                return None, False
            fields = FIELDS.replace("pattern|", "")
            out, params = [], {"list": "abusefilters", "abflimit": "max", "abfprop": fields}
            continue
        out += data["query"]["abusefilters"]
        if "continue" not in data:
            return out, "pattern" in fields
        params = {**params, **data["continue"]}


def page(client: Client, host: str, title: str) -> tuple[str | None, int | None, str]:
    data = client.action(
        host,
        {
            "prop": "revisions",
            "titles": title,
            "rvprop": "ids|timestamp|content",
            "rvslots": "main",
        },
    )
    p = data["query"]["pages"][0]
    if p.get("missing") or p.get("invalid"):
        return None, None, ""
    r = p["revisions"][0]
    return r["slots"]["main"].get("content", ""), r["revid"], r["timestamp"]


def rule_lines(text: str) -> list[tuple[int, str]]:
    """(line number, rule) of a spam list, comments dropped."""
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        rule = line.split("#", 1)[0].strip()
        if rule and not rule.startswith("<"):
            out.append((i, rule))
    return out


def read_edition(client: Client, wiki: str, host: str, today: str) -> tuple[list[dict], dict]:
    rows: list[dict] = []
    info: Counter = Counter()
    fs, readable = filters(client, host)
    info["patterns_readable"] = int(readable)
    info["filters_readable"] = int(fs is not None)
    for f in fs or []:
        private = bool(f.get("private") or f.get("protected"))
        info["filters"] += 1
        info["filters_private"] += private
        info["filters_enabled"] += bool(f.get("enabled"))
        if f.get("deleted"):
            info["filters_deleted"] += 1
            continue
        if private:
            if AI_WORDS.search(f.get("description", "")):
                info["private_filters_described_as_ai_or_tags"] += 1
            continue
        pattern = f.get("pattern") or ""
        desc = f.get("description", "")
        if readable:
            if not TAG_WORDS.search(pattern):
                continue
            matched_by = "pattern"
        else:  # the pattern is not shown: the description is the only clue
            if not (TAG_WORDS.search(desc) or AI_WORDS.search(desc)):
                continue
            matched_by = "description"
        rows.append(
            {
                "wiki": wiki,
                "rule_kind": "edit_filter",
                "rule_id": str(f["id"]),
                "description": f.get("description", ""),
                "actions": _actions(f.get("actions")),
                "enabled": bool(f.get("enabled")),
                "last_edit": f.get("lastedittime") or None,
                "mentions": mentions(pattern or desc),
                "tag_in_pattern": bool(TAG_VALUE.search(pattern)) if readable else None,
                "matched_by": matched_by,
                "hits": f.get("hits"),
                "url": f"https://{host}/wiki/Special:AbuseFilter/{f['id']}",
                "read_on": today,
            }
        )
    for kind, title in (
        ("spam_blacklist", "MediaWiki:Spam-blacklist"),
        ("spam_whitelist", "MediaWiki:Spam-whitelist"),
    ):
        text, _, ts = page(client, host, title)
        if text is None:
            continue
        info[f"{kind}_rules"] += len(rule_lines(text))
        for n, rule in rule_lines(text):
            if TAG_WORDS.search(rule) and QUERY_RULE.search(rule):
                rows.append(_list_row(wiki, host, kind, title, n, rule, ts, today))
            elif CHATBOT_DOMAIN.search(rule):
                info[f"{kind}_chatbot_domain_rules"] += 1
    text, _, _ = page(client, host, "MediaWiki:BlockedExternalDomains.json")
    if text:
        try:
            domains = [str(e.get("domain", "")) for e in json.loads(text) if isinstance(e, dict)]
        except ValueError:
            domains = []
        info["blocked_domains"] += len(domains)
        info["blocked_chatbot_domains"] += sum(bool(CHATBOT_DOMAIN.search(d)) for d in domains)
    return rows, dict(info)


def _actions(value: object) -> str:
    """A filter's actions, sorted and joined by ``|``; ``log_only`` when it has none."""
    items = value if isinstance(value, list) else str(value or "").split(",")
    out = sorted(str(a).strip() for a in items if str(a).strip())
    return "|".join(out) or "log_only"


def _list_row(
    wiki: str, host: str, kind: str, title: str, n: int, rule: str, ts: str, today: str
) -> dict:
    return {
        "wiki": wiki,
        "rule_kind": kind,
        "rule_id": f"line {n}",
        "description": rule,
        "actions": "block" if "blacklist" in kind else "allow",
        "enabled": True,
        "last_edit": ts or None,
        "mentions": mentions(rule),
        "tag_in_pattern": bool(TAG_VALUE.search(rule)),
        "matched_by": "rule",
        "hits": None,
        "url": f"https://{host}/wiki/{title.replace(' ', '_')}",
        "read_on": today,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--extra", nargs="*", default=[])
    args = ap.parse_args()
    exit_cleanly_on_term()
    client = Client(
        "data/usage_log.csv",
        limits=Limits(max_calls=BUDGET, kinds=("action",)),
        since=SINCE or now_utc(),
        respect_quiet=True,
    )
    host = hosts()
    wikis = top_editions(args.top)
    wikis += [w for w in args.extra if w not in wikis]
    today = date.today().isoformat()
    rows: list[dict] = []
    summary: dict = {"editions": wikis, "by_edition": {}}
    for wiki in wikis:
        r, info = read_edition(client, wiki, host[wiki], today)
        rows += r
        summary["by_edition"][wiki] = {**info, "rules_kept": len(r)}
        print(wiki, info, len(r), flush=True)
    text, _, ts = page(client, META, "Spam blacklist")
    meta_rules = rule_lines(text or "")
    for n, rule in meta_rules:
        if TAG_WORDS.search(rule) and QUERY_RULE.search(rule):
            rows.append(
                _list_row(
                    "metawiki", META, "global_spam_blacklist", "Spam blacklist", n, rule, ts, today
                )
            )
    summary["meta_global_blacklist"] = {
        "rules": len(meta_rules),
        "chatbot_domain_rules": sum(bool(CHATBOT_DOMAIN.search(r)) for _, r in meta_rules),
        "tag_rules": sum(1 for x in rows if x["rule_kind"] == "global_spam_blacklist"),
    }
    summary["rules_kept"] = len(rows)
    summary["rules_by_kind"] = dict(Counter(x["rule_kind"] for x in rows))
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "edition_rules.jsonl").open("w", encoding="utf-8") as fh:
        for x in rows:
            fh.write(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n")
    (OUT / "edition_rules_summary.json").write_text(
        json.dumps(summary, indent=1, ensure_ascii=False)
    )
    print(json.dumps({k: v for k, v in summary.items() if k != "by_edition"}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
