"""The data card (the dataset's ``README.md``): its facts, gathered from the tables and the
results files, and its text. Every number on the card comes from ``gather_facts``.
"""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from chattagcite import release

TABLES_DIR = Path("data/interim/tables")
S3 = Path("data/interim/s3/results")
S4 = Path("data/interim/s4/results")
RULES_SUMMARY = Path("data/interim/s3/edition_rules_summary.json")
MARKS = Path("data/interim/history/bot_marks.jsonl")
#: Editions whose stripped tags are given on their own (78 to 89% of their removals).
OWN_LANGS = ("hewiki", "ukwiki", "idwiki")
STREAM = Path("data/raw/stream/manifest.jsonl")
#: Editions whose edit filters only registered users can read (`edition_rules`).
HIDDEN_FILTER_EDITIONS_KEY = "patterns_readable"
TYPE_ORDER = (
    "tag_stripped",
    "revert",
    "citation_removed",
    "section_removed",
    "article_redirected",
    "article_deleted",
    "unknown",
)
LANG = {
    "enwiki": "English",
    "fawiki": "Persian",
    "hewiki": "Hebrew",
    "ukwiki": "Ukrainian",
    "zhwiki": "Chinese",
    "idwiki": "Indonesian",
    "jawiki": "Japanese",
    "dewiki": "German",
    "eswiki": "Spanish",
    "frwiki": "French",
    "itwiki": "Italian",
    "ruwiki": "Russian",
    "ptwiki": "Portuguese",
    "arwiki": "Arabic",
    "plwiki": "Polish",
    "nlwiki": "Dutch",
    "cawiki": "Catalan",
    "kowiki": "Korean",
    "viwiki": "Vietnamese",
    "fiwiki": "Finnish",
    "trwiki": "Turkish",
    "huwiki": "Hungarian",
    "cswiki": "Czech",
    "svwiki": "Swedish",
    "nowiki": "Norwegian",
    "skwiki": "Slovak",
    "bgwiki": "Bulgarian",
    "elwiki": "Greek",
}


def _json(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _rows(name: str) -> list[dict[str, Any]]:
    return pq.read_table(TABLES_DIR / f"{name}.parquet").to_pylist()


def bot_marks(links: list[dict[str, Any]], filt: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The dated removals' bot marks: stripped tags, other types, and the stripped tags of
    Hebrew, Ukrainian and Indonesian, with the day the bot groups were read."""
    rows = [(r["wiki"], r["removal_type"], r.get("removed_by_bot")) for r in links
            if r.get("removed_rev_id") is not None]  # fmt: skip
    rows += [("enwiki", r["removal_type"], r.get("removed_by_bot")) for r in filt
             if r.get("removed_rev_id") is not None and not r.get("reached_snapshot")]  # fmt: skip
    if not any(m for _, _, m in rows):
        return None

    def count(sel: list[tuple[str, str, Any]]) -> dict[str, int]:
        c = Counter(m for _, _, m in sel)
        return {"yes": c["yes"], "no": c["no"], "known": c["yes"] + c["no"]}

    marks = (
        [json.loads(x) for x in MARKS.read_text(encoding="utf-8").splitlines() if x]
        if MARKS.exists()
        else []
    )
    days = sorted({m["lists_read"] for m in marks})
    return {
        "stripped": count([x for x in rows if x[1] == "tag_stripped"]),
        "other": count([x for x in rows if x[1] != "tag_stripped"]),
        "own_stripped": {
            w: count([x for x in rows if x[1] == "tag_stripped" and x[0] == w]) for w in OWN_LANGS
        },
        "unknown": sum(m == "unknown" for _, _, m in rows),
        "not_marked": sum(m is None for _, _, m in rows),
        "lists_read": days[0] if len(days) == 1 else (f"{days[0]} to {days[-1]}" if days else ""),
    }


def bot_pages() -> dict[str, Any] | None:
    """The bot-page search: approvals that name a bot and mention tracking parameters."""
    d = _json(S4 / "bot_pages.json")
    if not d:
        return None
    named = []
    for k in d["bot_pages_kept"]:
        if not k["names_bot"]:
            continue
        last = k["title"].rsplit("/", 1)[-1]
        bot, _, task = last.rpartition(" ")
        if not task.isdigit():
            bot, task = last, "1"
        chk = next((c for c in d.get("checked", []) if c["title"] == k["title"]), None)
        if chk is None or not chk.get("approved"):
            continue  # a request not read, or not approved, is not an approval
        named.append(
            {"wiki": k["wiki"], "title": k["title"], "bot": bot, "task": task, "does": chk["does"]}
        )
    return {"editions": d["editions"], "approvals_naming_a_bot": named}


def gather_facts() -> dict[str, Any]:
    links = _rows("links")
    art = [r for r in links if r["namespace"] == 0]
    counts = _rows("counts")
    snaps = _rows("snapshots")
    filt = [r for r in _rows("enwiki_filter_additions") if r["namespace"] == 0]
    last = max(r["snapshot"] for r in counts)
    first_by_wiki: dict[str, Any] = {}
    for r in snaps:
        first_by_wiki[r["wiki"]] = min(first_by_wiki.get(r["wiki"], r["snapshot"]), r["snapshot"])
    on_last = [r for r in counts if r["snapshot"] == last]

    def group(ns: int | None) -> str:
        if ns is None:
            return "unknown"
        if ns == 0:
            return "articles"
        if ns in (2, 3):
            return "user"
        if ns in (4, 5):
            return "project"
        return "other"

    last_by_group: Counter = Counter()
    for r in on_last:
        last_by_group[group(r["namespace"])] += r["links"]
    gone = [r for r in art if r["status"] == "gone"]
    by_ed: dict[str, Counter] = defaultdict(Counter)
    for r in gone:
        by_ed[r["wiki"]][r["removal_type"] or "unknown"] += 1
    route = [r for r in filt if r["reached_snapshot"] is False and r["remove_status"] is not None]
    route_types = Counter(
        r["removal_type"] or "unknown" for r in route if r["remove_status"] == "found"
    )
    route_types["unknown"] += sum(r["remove_status"] != "found" for r in route)
    add_status = Counter(r["add_status"] for r in art)
    dated = [r for r in art if r["added_at"] is not None]
    survived = sum(r["survived_to_first_snapshot"] for r in dated)
    numbers = _json(S4 / "numbers.json") or {}
    series = []
    p = S4 / "english_series_by_namespace.csv"
    if p.exists():
        series = list(csv.DictReader(p.open(encoding="utf-8")))
    # the rules step's own summary (the monthly job rewrites it); S3's copy if it is missing
    rules = _json(RULES_SUMMARY) or _json(S3 / "edition_rules_summary.json") or {}
    hidden_editions = [
        w for w, v in rules.get("by_edition", {}).items() if not v.get(HIDDEN_FILTER_EDITIONS_KEY)
    ]
    stream = None
    if STREAM.exists():
        lines = [json.loads(x) for x in STREAM.read_text(encoding="utf-8").splitlines() if x]
        if lines:
            first = lines[0]
            stream = {
                "first_run": first["started"][:10],
                "windows": len(lines),
                # the dense topic, which carries nearly every edit, starts last: cover from it
                "from": max(v["first"]["dt"][:10] for v in first["topics"].values() if v["first"]),
                "through": max(m["end"][:10] for m in lines),
                "rows": sum(m["rows"] for m in lines),
                "editions": len({w for m in lines for w in m["rows_by_edition"]}),
            }
    return {
        "last_snapshot": str(last),
        "first_snapshot": str(min(first_by_wiki.values())),
        "editions_read": len(first_by_wiki),
        "first_snapshot_by_group": {
            "enwiki": str(first_by_wiki.get("enwiki")),
            "big": str(first_by_wiki.get("dewiki")),
            "rest": str(min(first_by_wiki.values())),
        },
        "snapshot_files": len(snaps),
        "last_snapshot_links": sum(r["links"] for r in on_last),
        "last_snapshot_by_group": dict(last_by_group),
        "last_snapshot_editions": len({r["wiki"] for r in on_last if r["links"]}),
        "article_links": len(art),
        "articles": len({(r["wiki"], r["page_id"]) for r in art}),
        "article_editions": len({r["wiki"] for r in art}),
        "article_links_gone": len(gone),
        "article_links_dated": len(dated),
        "dated_survived": survived,
        "dated_added_after_first": len(dated) - survived,
        "add_status": dict(add_status),
        "removals_by_edition": {w: dict(c) for w, c in by_ed.items()},
        "removals_all": dict(sum(by_ed.values(), Counter())),
        "route_no_snapshot": len(route),
        "route_types": dict(route_types),
        "numbers": numbers,
        "series": series,
        "deletion_correction": list(
            csv.DictReader((S3 / "enwiki_deletion_correction.csv").open(encoding="utf-8"))
        )
        if (S3 / "enwiki_deletion_correction.csv").exists()
        else [],
        "time_to_removal": _json(S3 / "time_to_removal.json") or {},
        "handcheck": _json(S3 / "handcheck_agreement.json"),
        "handcheck_without_exposed": _json(S3 / "handcheck_agreement_without_exposed.json"),
        "handcheck_in_sample": _json(S3 / "handcheck_agreement_in_sample.json"),
        "handcheck_fresh": _json(S4 / "handcheck_fresh_agreement.json"),
        "views": _json(S3 / "views_while_present.json") or {},
        "rules": {
            "kept": rules.get("rules_kept"),
            "editions_read": len(rules.get("by_edition", {})),
            "hidden_editions": hidden_editions,
            "meta_rules": rules.get("meta_global_blacklist", {}).get("rules"),
        },
        "stream": stream,
        "bot_pages": bot_pages(),
        "bot_marks": bot_marks(art, _rows("enwiki_filter_additions")),
        "rule_editions": sorted({r["wiki"] for r in _rows("edition_rules")}),
        "regimes": [
            {k: (str(v) if v is not None else None) for k, v in r.items()} for r in _rows("regimes")
        ],
    }


# -- text -------------------------------------------------------------------------------------


def _n(x: Any) -> str:
    return f"{int(x):,}"


def _r(x: float) -> int:
    """Rounded half up (0.525 is 53%, not 52%)."""
    return int(x + 0.5)


def _pct(a: float, b: float) -> str:
    return f"{100 * a / b:.0f}%" if b else "-"


def _mb(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{n / 1e3:.0f} kB"


def front_matter() -> str:
    lines = [
        "---",
        "license: cc0-1.0",
        "pretty_name: ChatTagCite",
        "language:",
        "- multilingual",
        "tags:",
        "- wikipedia",
        "- citations",
        "- chatbots",
        "- link-tracking",
        "- computational-social-science",
        "size_categories:",
        "- 100K<n<1M",
        "configs:",
    ]
    for t in release.TABLES:
        lines.append(f"- config_name: {t}")
        if t == release.DEFAULT_CONFIG:
            lines.append("  default: true")
        lines += ["  data_files:", "  - split: train", f"    path: data/{t}.parquet"]
    lines.append("---")
    return "\n".join(lines)


def removal_table(f: dict[str, Any]) -> str:
    by = f["removals_by_edition"]
    head = "| edition | gone | " + " | ".join(f"`{t}`" for t in TYPE_ORDER) + " |"
    sep = "|---|---:|" + "---:|" * len(TYPE_ORDER)

    def row(label: str, c: dict[str, int]) -> str:
        total = sum(c.values())
        cells = []
        for t in TYPE_ORDER:
            n = c.get(t, 0)
            cells.append(f"{_n(n)} ({_pct(n, total)})" if total >= 30 else _n(n))
        return f"| {label} | {_n(total)} | " + " | ".join(cells) + " |"

    out = [head, sep, row("**all editions**", f["removals_all"])]
    big = sorted(by.items(), key=lambda kv: -sum(kv[1].values()))
    for w, c in big:
        if sum(c.values()) >= 30:
            out.append(row(LANG.get(w, w), c))
    rest = Counter()
    for _w, c in big:
        if sum(c.values()) < 30:
            rest.update(c)
    if rest:
        out.append(row(f"other editions ({sum(1 for _, c in big if sum(c.values()) < 30)})", rest))
    out.append(row("English filter route, never in a snapshot", f["route_types"]))
    return "\n".join(out)


def fresh_text(f: dict[str, Any]) -> str:
    fr = f.get("handcheck_fresh")
    if not fr:
        return (
            "**A fresh blind check is under way:** 40 other removals, drawn after the rules were "
            "frozen (about 15 of them from the English filter route), labelled blind. Its "
            "result, out-of-sample, will stand beside the first one here."
        )
    a, s, w = fr["all"], fr["sure"], fr["weighted"]
    pools = fr["by_pool"]
    pair = {"section_removed", "citation_removed"}
    off = {k: n for k, n in a["confusion"].items() if len(set(k.split(" -> "))) == 2}
    both = sum(n for k, n in off.items() if set(k.split(" -> ")) == pair)
    involve = sum(n for k, n in off.items() if pair & set(k.split(" -> ")))
    others = [t for t in a["by_rule_type"] if t not in pair and a["by_rule_type"][t]["labelled"]]
    o_lab = sum(a["by_rule_type"][t]["labelled"] for t in others)
    o_agr = sum(a["by_rule_type"][t]["agree"] for t in others)
    return (
        f"**The fresh blind check (out-of-sample).** {a['labelled']} other removals, drawn with "
        f"a new seed after the rules were frozen and labelled blind by the author, as the one "
        f"coder (15 `section_removed`, "
        f"15 `citation_removed` and 10 of the other types; "
        f"{pools['filter_route']['all']['labelled']} from the English filter route's links that "
        f"no snapshot holds): **{a['agree']} of {a['labelled']} agree, kappa {a['kappa']}** "
        f"({s['agree']} of {s['labelled']} rows marked sure, kappa {s['kappa']}). By pool: "
        f"{pools['snapshot']['all']['agree']} of {pools['snapshot']['all']['labelled']} among "
        f"links a snapshot holds, {pools['filter_route']['all']['agree']} of "
        f"{pools['filter_route']['all']['labelled']} among the filter route's. The other types "
        f"agreed {o_agr} of {o_lab}; {'every' if involve == sum(off.values()) else 'most'} "
        f"disagreement involved `section_removed` or `citation_removed` ({both} between the two, "
        f"the rest where the author saw a stripped tag), and with the two merged "
        f"{a['agree'] + both} of {a['labelled']} agree. Weighted by the population's types and "
        f"pools, {100 * w['share']:.1f}% of the typed removals would be typed as the author "
        f"typed them; the heaviest cells (reverts and stripped tags of the filter route) rest on "
        f"one labelled row each, and {single_row_weight(w)}, so this weighted figure is rough. "
        f"The sample was drawn mostly "
        f"from the two types where the first check disagreed, so its plain share is lower by "
        f"design."
    )


def single_row_weight(w: dict[str, Any]) -> str:
    """How much of the weighted figure rests on the three heaviest cells with one labelled row."""
    cells = w.get("cells") or {}
    total = sum(c["population"] for c in cells.values()) or 1
    one = sorted((c["population"] for c in cells.values() if c["labelled"] == 1), reverse=True)
    share = sum(one[:3]) / total
    words = "about half" if 0.45 <= share <= 0.55 else f"{_r(100 * share)}%"
    return f"{words} of that weight rests on three labelled rows"


def removed_means(km: dict[str, Any]) -> str:
    """What "removed" covers in the time to removal, with the stripped tags' share."""
    st = km.get("tag_stripped_among_removed_within")
    types = km.get("types_removed_within_30_days") or {}
    if not st:
        return ""
    total30 = sum(types.values())
    reverts = types.get("revert", 0)
    return (
        "Here a link is removed when the tagged link left the page: with its citation, or with "
        "only its tag stripped (on English Wikipedia, PrimeBOT's approved monthly run strips "
        "every `utm_` parameter). Stripped tags are "
        f"{_r(100 * st['1']['share'])}% of the links removed within a day "
        f"({_n(st['1']['tag_stripped'])} of {_n(st['1']['removed'])}), "
        f"{_r(100 * st['7']['share'])}% within a week and {_r(100 * st['30']['share'])}% within "
        "30 days; the rest left together with their citation, most of them in reverts "
        f"({_r(100 * reverts / total30) if total30 else 0}% of the links removed within 30 days)."
    )


def bot_text(f: dict[str, Any]) -> str:
    b = f.get("bot_pages")
    if not b:
        return ""
    named = b["approvals_naming_a_bot"]
    if not named:
        return (
            f"No bot approval in the project pages of the {b['editions']} editions with the "
            "most tagged links mentions tracking parameters."
        )
    t = named[0]
    if f.get("bot_marks"):  # the bot mark counts them (bot_mark_text, next)
        tail = (
            "How many removals bot accounts made is counted next; the others came from editors, "
            "some using tools."
        )
    else:
        tail = (
            "The search cannot tell which removals that bot made: a stripped tag may come from "
            "an editor, a tool or a bot."
        )
    return (
        f"Of the bot approvals in the project pages of the {b['editions']} editions with the "
        f"most tagged links, {'one mentions' if len(named) == 1 else f'{len(named)} mention'} "
        f"tracking parameters: {t['bot']}'s task {t['task']} on {LANG.get(t['wiki'], t['wiki'])} "
        f"Wikipedia ({t['title']}), which {t['does']}, chatbots' tags among them. {tail}"
    )


def bot_mark_text(f: dict[str, Any]) -> str:
    """The bot accounts' share of the dated removals (``removed_by_bot``), beside the stripped
    tags: overall, and in the editions where stripped tags are most of the removals."""
    b = f.get("bot_marks")
    if not b or not b.get("stripped", {}).get("known"):
        return ""
    st, other, own = b["stripped"], b["other"], b["own_stripped"]

    def pct(x: dict[str, Any]) -> str:
        return f"{_r(100 * x['yes'] / x['known'])}%" if x.get("known") else "-"

    each = [
        f"{pct(own[w])} in {LANG.get(w, w)} ({_n(own[w]['yes'])} of {_n(own[w]['known'])})"
        for w in OWN_LANGS
        if own.get(w, {}).get("known")
    ]
    langs = (", ".join(each[:-1]) + " and " + each[-1]) if len(each) > 1 else "".join(each)
    unknown = (
        "every removing edit's account could be read"
        if not b["unknown"]
        else f"{_n(b['unknown'])} removals are `unknown` (the account is hidden, or the edit "
        "cannot be read)"
    )
    return (
        f"Accounts in a bot group made {pct(st)} of the dated stripped-tag removals "
        f"({_n(st['yes'])} of {_n(st['known'])}) and {pct(other)} of the other dated removals "
        f"({_n(other['yes'])} of {_n(other['known'])}); of the stripped tags, {langs}. The mark "
        f"(`removed_by_bot`) is the account's bot group when the groups were read "
        f"({b['lists_read']}), not at the time of the edit; {unknown}."
    )


def card_text(f: dict[str, Any]) -> str:
    num = f.get("numbers") or {}
    km = num.get("english_time_to_removal", {})
    kmd = km.get("kaplan_meier", {}).get("removed_within_days", {})
    cov = num.get("filter_coverage", {})
    ser = num.get("english_series", {})
    hc, hx, hi = f["handcheck"], f["handcheck_without_exposed"], f["handcheck_in_sample"]
    views = f["views"]
    rules = f["rules"]
    hidden = f["hidden"]
    rows = f["rows"]
    sizes = f.get("sizes", {})
    g = f["last_snapshot_by_group"]
    st = f.get("stream")
    draft = (
        "> **DRAFT.** This card and its files are a draft for review; version "
        f"{f['version']} is not released yet.\n\n"
        if f.get("draft")
        else ""
    )
    repo = (
        f"The code that builds it is at {release.REPO_URL} (Apache-2.0)."
        if f.get("repo_public")
        else "The code that builds it will be published under Apache-2.0."
    )
    doi = f" DOI: [{f['doi']}](https://doi.org/{f['doi']})." if f.get("doi") else ""
    zenodo = (
        " The code and documents that build the dataset (no data table) are archived on Zenodo: "
        f"<https://doi.org/{release.ZENODO_CONCEPT_DOI}> (all versions)."
        if f.get("repo_public")
        else ""
    )
    ns_rows = []
    for r in f["series"]:
        if r["month"] in ("2026-09", "2026-10", "2026-11"):
            ns_rows.append(r)
    ns_keys = [k for k in (f["series"][0].keys() if f["series"] else []) if k.startswith("ns_")]
    ns_table = ""
    if ns_rows:
        ns_table = (
            "| month | articles | other pages | "
            + " | ".join(f"ns {k[3:]}" for k in ns_keys)
            + " |\n|---|---:|---:|"
            + "---:|" * len(ns_keys)
            + "\n"
            + "\n".join(
                f"| {r['month']} | {_n(r['article_links_counted'])} | "
                f"{_n(r['other_pages_counted'])} | "
                + " | ".join(_n(r.get(k) or 0) for k in ns_keys)
                + " |"
                for r in ns_rows
            )
        )
    files_rows = "\n".join(
        f"| `{t}` | {_n(rows[t])} | {_mb(sizes.get(f'data/{t}.parquet', 0))} | "
        f"{_mb(sizes.get(f'csv/{t}.csv.gz', 0))} |"
        for t in release.TABLES
    )
    hid_rows = "\n".join(
        f"| `{t}` | "
        + ", ".join(f"{k.replace('_', ' ')} {_n(v)}" for k, v in hidden.get(t, {}).items())
        + " |"
        for t in release.LINK_TABLES
    )
    regimes = "\n".join(
        f"| `{r['tag']}` | {r['chatbot']} | {r['start'] or ''} | {r['end'] or ''} | {r['change']} |"
        for r in f["regimes"]
    )
    dc = {r["month"]: r for r in f["deletion_correction"]}
    pair = {"section_removed", "citation_removed"}
    merged = hc["all"]["agree"] + sum(
        n for k, n in hc["all"]["confusion"].items() if set(k.split(" -> ")) == pair
    )

    def dcm(m: str) -> str:
        r = dc.get(m)
        return f"{_n(r['article_links_counted'])} → {_n(r['article_links_scaled'])}" if r else "-"

    c25, c26 = cov.get("2025_h2", {}), cov.get("from_2026_07", {})
    stream_text = (
        f"Since {st['first_run']}, a job on the maintainer's computer replays Wikimedia's "
        "EventStreams `page-links-change` every three days and keeps the tagged links added to "
        "and removed from every Wikipedia, with the day, the page and a yes/no mark for edits "
        "made by a bot account (nothing else about who edited). Its first replay reached back "
        f"to {st['from']}. These rows are **not in {f['version']}**: they join a monthly version "
        "after a session checks them (planned with January 2027's), and they will catch links "
        "added and removed between two monthly dumps in every edition, not only English."
        if st
        else "A job that replays Wikimedia's EventStreams every three days is being set up; "
        "its rows will join a later monthly version after they are checked."
    )
    return f"""{front_matter()}

# ChatTagCite

{draft}![ChatTagCite: chatbot-tagged links in English Wikipedia articles, stacked by the day each was added, dark for links later removed and grey for links still there](chattagcite_cover.png)

Wikipedia citations whose links carry a chatbot's tracking tag (`utm_source=chatgpt.com`,
`utm_source=openai`, `utm_source=copilot.com` and a few probes), in every Wikipedia edition the
monthly dumps cover: when each link appeared and when and how it was removed, the site it
points to, and how many people read the article meanwhile. Version {f["version"]} covers the
monthly dumps from {f["first_snapshot"]} to {f["last_snapshot"]}.

**{release.TRACE}**

## Start here

- **`00_start_here.csv`** ({_n(f["start_rows"])} rows; it opens in a spreadsheet) and
  **`00_start_here.xlsx`** (the same rows, with a Read me sheet and a Fields sheet): one row per
  tagged link in an article, with the article's address, when the link was first and last seen
  in a monthly dump, the UTC days it was added and removed, how it was removed, and the views
  of the article while it was there.
- **`fields.csv`** says what every column of every file means; **`codebook.csv`** says what
  every code means (removal types, tags, statuses, namespaces).
- In Python, one table in one line:

```python
from datasets import load_dataset

links = load_dataset("{release.DATASET}", "links", split="train")
```

On {f["last_snapshot"]}, the dumps held {_n(f["last_snapshot_links"])} tagged links in
{_n(f["last_snapshot_editions"])} editions: {_n(g.get("articles", 0))} in articles,
{_n(g.get("other", 0))} on other listed pages (talk pages, drafts, templates and the like), and
{_n(g.get("user", 0) + g.get("project", 0) + g.get("unknown", 0))} on user and project pages or
pages whose namespace is unknown, which are counted, never listed. Over the whole span,
{_n(f["article_links"])} tagged links sat in {_n(f["articles"])} articles of
{_n(f["article_editions"])} editions; {_n(f["article_links_gone"])} of them were gone by the last
dump.

## What a tag is

A chatbot adds its tag to the links it shows, so that the site it links to can tell where a
visit came from. A link copied from a chatbot's answer into Wikipedia keeps the tag unless
someone removes it.

| tag | chatbot | from | to | what changed |
|---|---|---|---|---|
{regimes}

## The tables

| table | rows | Parquet | gzipped CSV |
|---|---:|---:|---:|
{files_rows}

- **`links`** (the default): one row per tagged link over its life, on one page: the snapshots
  that hold it, the UTC days of the edits that added and removed it, how it was removed, and the
  article's views while it was there. Adding and removal days are searched for article links
  only.
- **`link_snapshots`**: one row per tagged link per monthly snapshot (the dump of the 1st).
- **`counts`**: tagged links per edition, snapshot, tag and namespace, with every external
  link of the edition for scale. User and project pages are counted here.
- **`enwiki_filter_additions`**: English only. Each tagged link that an English revision caught
  by edit filter 1346 added, whether or not it lived until a monthly dump.
- **`regimes`**: the dated changes in how each chatbot tags its links, with their sources.
- **`edition_rules`**: the public edit filters that mark links with a chatbot's tag, in the 20
  editions with the most tagged links.

Every table is in `data/` as Parquet and in `csv/` as gzipped CSV. In the CSV files, yes and
no are 1 and 0, except `removed_by_bot`, written as yes, no or unknown; dates are YYYY-MM-DD
(UTC days), and an empty cell has no value. **No table holds a revision id or a time finer than
a day.**

Editions enter at different dumps: English from {f["first_snapshot_by_group"]["enwiki"]}, the
twelve next largest from {f["first_snapshot_by_group"]["big"]}, every other edition from
{f["first_snapshot_by_group"]["rest"]} (the oldest each keeps on the dump server). A link in an
edition's first snapshot **survived to it** (`survived_to_first_snapshot` = 1): its adding day
is real, but links added and removed before that snapshot are missing. Of the
{_n(f["article_links_dated"])} article links with an adding day, {_n(f["dated_added_after_first"])}
were added after their edition's first snapshot and {_n(f["dated_survived"])} survived to it.

## How a link leaves a page

For each gone article link, the edit that removed it was found in the page's history (texts
read in memory, never kept) and typed by rule. The first type that fits, in this order:

{chr(10).join(f"- **`{t}`**: {release.REMOVAL_TYPES[t]}" for t in ("article_deleted", "article_redirected", "revert", "tag_stripped", "section_removed", "citation_removed", "unknown"))}

Gone article links by edition (editions with at least 30; shares beside counts):

{removal_table(f)}

A stripped tag is the commonest removal in most editions. {release.STRIPPED} {bot_text(f)}
{bot_mark_text(f)}

**Time to removal.** Links that reach a monthly snapshot live longer, by selection: a median of
{f["time_to_removal"].get("snapshot_links_all", {}).get("median", "-")} days from adding to
removal. English shows what the snapshots miss (next sections): over every article link that
English edit filter 1346 saw added, whether or not it reached a snapshot
({_n(km.get("kaplan_meier", {}).get("links", 0))} links followed, links still present
censored at the last day they were seen), **{_r(100 * kmd.get("1", 0))}% were removed within a
day, {_r(100 * kmd.get("7", 0))}% within a week and {_r(100 * kmd.get("30", 0))}% within 30
days**. Of the links that never reached a snapshot, half were gone within
{km.get("never_reached_a_snapshot_median_hours", "-")} hours. {removed_means(km)}

## What is counted and never listed

No row of any table names a person. A user page's title is a username, and some project pages
are named after an account (investigations, noticeboards, requests), so:

- tagged links on pages in **namespaces 2 and 3** (user pages) and **4 and 5** (project pages)
  are counted, never listed: they appear in `counts` only;
- so are tagged URLs whose target is a page in those namespaces (their address holds the name);
- so are rows whose page's namespace is unknown (deleted pages that no dump read lists);
  `counts` gives them with an empty namespace.

Rows left out of the listing tables in this version:

| table | counted, never listed |
|---|---|
{hid_rows}

The history read two things about removing edits only, each asked for by revision id and read
in memory: the edit's summary, for a yes or no on reverts, and the edit's user, matched against
the edition's and the global bot lists, for a yes, no or unknown on bots (`removed_by_bot`).
Only those answers are kept, never a summary or an account.

## How good the removal types are

The author, as the one coder, labelled removals blind, in a workbook whose rows were shuffled and showed no rule's
type: **{hc["all"]["agree"]} of {hc["all"]["labelled"]} agree with the rules, Cohen's kappa
{hc["all"]["kappa"]}** ({hc["sure"]["agree"]} of {hc["sure"]["labelled"]} rows marked sure,
kappa {hc["sure"]["kappa"]}). Without the two rows whose rules' types had been shown before
labelling: {hx["all"]["agree"]} of {hx["all"]["labelled"]}, kappa {hx["all"]["kappa"]}. Every
disagreement involved `citation_removed`; with `section_removed` and `citation_removed` merged,
the blind agreement is {merged} of {hc["all"]["labelled"]}. The rules were then refined on these rows; on the same rows
they agree {hi["all"]["agree"]} of {hi["all"]["labelled"]} (kappa {hi["all"]["kappa"]}), an
in-sample figure, not an estimate.

{fresh_text(f)}

## English: the edit filter route

English edit filter 1346 marks edits that add chatbot-tagged links (it logged them from
1 March to 19 July 2025 and has tagged them since). Read from its public log and the
`change_tag` table, it gives the English additions day by day, including links removed before
any monthly dump: {_n(f["route_no_snapshot"])} article links it saw added never reached a
snapshot (another {_n(km.get("no_snapshot_added_after_last_dump", 0))}, added after the last
dump, wait for the next one).

It is a lower bound twice over:

- **Misses.** Of the English article links that the history dated in the filter's tagging
  era and that reached a snapshot, the filter saw the adding edit of
  {_r(c25.get("lowest", 0) * 100)} to {_r(c25.get("highest", 0) * 100)}% a month in the second
  half of 2025 ({_r(c25.get("pooled", 0) * 100)}% pooled) and {_r(c26.get("lowest", 0) * 100)} to
  {c26.get("highest", 0) * 100:.1f}% from July 2026 ({_r(c26.get("pooled", 0) * 100)}% pooled).
- **Deletions.** Revisions later deleted leave the public log. Scaling each month by the share
  still public gives, for article links, counted → scaled: March 2025 {dcm("2025-03")},
  January 2026 {dcm("2026-01")}, May 2026 {dcm("2026-05")}, November 2026 {dcm("2026-11")}.
  The scaled figure assumes deleted revisions added links at the same rate: it is a
  correction, not a ceiling.

Articles and other pages apart (other pages counted by namespace; user pages counted, never
listed): article links fell after English Wikipedia's guideline on [writing articles with large language models](https://en.wikipedia.org/wiki/Wikipedia:Writing_articles_with_large_language_models) changed on 20 March 2026, from a mean of
{_r(ser.get("articles_counted_mean", [0, 0])[0])} a month (March 2025 to February 2026) to
{_r(ser.get("articles_counted_mean", [0, 0])[1])} (April to November 2026) as counted, or
{_r(ser.get("articles_scaled_mean", [0, 0])[0])} and {_r(ser.get("articles_scaled_mean", [0, 0])[1])} scaled; other pages rose to {_n((ser.get("other_pages_2026_10_and_11") or [0, 0])[0])} in October
and {_n((ser.get("other_pages_2026_10_and_11") or [0, 0])[1])} in November 2026. This describes the series; it is not an estimate of the guideline's effect: the filter only logged, without tagging, until 19 July 2025 and missed more additions in 2025, and deletions and the chatbots' own tagging changed over the same months.

{ns_table}

## Readers

`views_while_present` adds the article's daily views (Wikimedia's Analytics API: all access,
`user` agent) from the day the link was added to the day it was removed, or to the last full
day for a link still present: {_n(views.get("with_views_while_present", 0))} article links have
it, {_n(views.get("views_sum", 0))} views in all, a median of
{_n(views.get("per_link", {}).get("median", 0))} per link.

- These are **views of the article while the tagged link was in it, not views or clicks of the
  link**. For a stripped tag, the citation stays after the end date: the count stops where the
  trace stops.
- An article with several tagged links counts once per link.
- Wikimedia changed how it tells people from automated traffic three times inside the window,
  so views across these days are not comparable: **2025-03-15** (improvements to bot
  detection, mid-March; no exact day is published), **2026-06-20** (the first day re-processed
  with KAPOW, the new bot detection) and **2026-10-26** (KAPOW deployed). Days before 20 June
  2026 count more traffic as human than days after.

## Edit filters and rules (`edition_rules`)

The public edit filters of the {rules["editions_read"]} editions with the most tagged links
(and Meta's global spam list, {_n(rules["meta_rules"] or 0)} rules) were read for rules that mark
or block chatbot-tagged links: {rules["kept"]} filters in {len(f["rule_editions"])} editions. **{len(rules["hidden_editions"])} editions ({", ".join(LANG.get(w, w) for w in rules["hidden_editions"])})
show their filters only to registered users, so for them the table is unknown, not empty.**
No spam-list rule reaches the tag itself.

## What an absent row means

- **No row in `link_snapshots` or `links`:** no tagged link on a listed page in the dumps
  read; or the link was added and removed between two monthly dumps (English additions of that
  kind are in `enwiki_filter_additions`); or it sits on a page that is counted, never listed.
- **No row in `counts`** for an edition, snapshot, tag and namespace: no tagged link there in
  that dump, if the edition's dumps were read from that month (see the entry dates above).
- **An empty adding or removal day:** not searched (outside the article namespace), or the
  search could not date it (`add_status` and `remove_status` say why).
- **An empty `views_while_present`:** an end is not dated, or the article had no views data.
- **No row in `edition_rules`** for an edition: none of its public filters marks the tag, or
  (for the editions above) its filters are not public.

## The stream job

{stream_text}

## How the values were made

**No language model produced any value.** Every value is extracted by rule from Wikimedia's
public data: the monthly dumps of each edition's `externallinks` and `page` tables (every
file's SHA-1 checked), English `change_tag` and edit filter 1346's public log, the Action API
(page ids, titles, revisions read in memory) and the Analytics API (page views). No page text
is kept. Requests followed Wikimedia's API etiquette (one at a time, `maxlag`, a project
User-Agent with a contact page, back-off on errors). {repo}

## License and citation

The data are dedicated to the public domain under **CC0 1.0**. `LICENSES.md` says where every
value comes from. Please cite the dataset as:

> Kraishan, O. (2026). *ChatTagCite: Wikipedia citations whose links carry a chatbot's
> tracking tag* (Version {f["version"]}) [Data set]. Hugging Face. {release.HF_URL}{doi}

`CITATION.cff` holds the same.{zenodo} Wikipedia and Wikimedia are trademarks of the
Wikimedia Foundation; ChatTagCite is independent of it.
"""
