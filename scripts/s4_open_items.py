"""The open items of the last session, as counts: a fresh scan of every file on disk for titles
of pages in the user namespaces, the pages named in the first session's committed usage-log lines
resolved to their namespaces, and the removals the retype could not read.

    python scripts/s4_open_items.py scan [--extra DIR ...]
    python scripts/s4_open_items.py s1-lines --log FILE      # FILE: the committed log's lines
    python scripts/s4_open_items.py retype-missing

Nothing here prints a title or a page id: only counts. Results go to data/interim/s4/results/.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import re
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qs, unquote

from chattagcite import privacy
from chattagcite.http import Client, Limits, now_utc

OUT = Path("data/interim/s4/results")
LOG = Path("data/usage_log.csv")
HISTORY = Path("data/interim/history/results.jsonl")
PER_ARTICLE = re.compile(r"/metrics/pageviews/per-article/([a-z0-9.-]+)/[^/]+/[^/]+/([^/]+)/")


def _s3_scan_module():
    spec = importlib.util.spec_from_file_location("s3ut", Path("scripts/s3_user_titles.py"))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def scan(extra: list[str]) -> dict:
    """The earlier scan with its current rules (redacted and titled URLs apart), plus the
    stream pilot, the bundles' zip members and the hand-check workbook's text."""
    mod = _s3_scan_module()
    mod.OUT = OUT  # write beside this session's results, not over the last session's
    unknown: Counter = Counter()

    class _Shim:
        """``privacy`` for the scan, counting URLs to wikis whose names are not cached (the
        edition rules' own filter pages, added after the last scan) instead of stopping."""

        def __getattr__(self, name: str):
            return getattr(privacy, name)

        @staticmethod
        def is_user_page_url(url: str, names) -> bool:
            try:
                return privacy.is_user_page_url(url, names)
            except privacy.UnknownNamespaces as exc:
                unknown[str(exc.args[0])] += 1
                return False

    mod.privacy = _Shim()
    out = mod.scan(extra)
    out["urls_to_wikis_without_cached_names"] = dict(unknown)
    import pyarrow.parquet as pq

    rule_urls = pq.read_table("data/interim/tables/edition_rules.parquet").column("url")
    out["edition_rules_urls"] = {
        "rows": len(rule_urls),
        "special_or_mediawiki_pages": sum(
            bool(re.search(r"/wiki/(Special|MediaWiki):", u)) for u in rule_urls.to_pylist()
        ),
    }
    nm = privacy.load_names(mod.NAMES_FILE)
    rx = mod._prefix_regex(nm)

    c = Counter()
    adds = Path("data/interim/eventstreams/pilot_adds.jsonl")
    for line in adds.open(encoding="utf-8"):
        a = json.loads(line)
        c["rows"] += 1
        c["user_rows"] += a.get("namespace") in (2, 3)
        c["user_rows_with_page_id"] += a.get("namespace") in (2, 3) and a.get("page_id") is not None
        c["rows_with_title_field"] += "title" in a
        try:
            hit = privacy.is_user_page_url(a["url"], nm)
        except privacy.UnknownNamespaces:
            hit = False
            c["urls_to_unknown_wiki"] += 1
        c["user_page_urls"] += hit and privacy.REDACTED not in a["url"]
    out["eventstreams_pilot_adds"] = dict(c)

    c = Counter()
    for z in sorted(Path("reports/bundles").glob("*.zip")):
        with zipfile.ZipFile(z) as zf:
            for name in zf.namelist():
                if not name.endswith((".json", ".jsonl", ".csv", ".md", ".txt", ".log")):
                    continue
                text = zf.read(name).decode("utf-8", "replace")
                c["members_scanned"] += 1
                n = len(rx.findall(text))
                if n:
                    c[f"matches:{z.name}"] += n
    out["bundles"] = dict(c)

    c = Counter()
    for book in sorted(Path("reports/handcheck").glob("*.xlsx")):
        with zipfile.ZipFile(book) as zf:
            for name in zf.namelist():
                if name.endswith(".xml"):
                    text = zf.read(name).decode("utf-8", "replace")
                    n = len(rx.findall(text))
                    c["parts_scanned"] += 1
                    if n:
                        c[f"matches:{book.name}"] += n
    out["handcheck_workbooks"] = dict(c)
    out["scanned_at"] = now_utc()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "user_titles_rescan.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    return out


def s1_names(log: Path) -> dict[str, dict[str, set[str]]]:
    """Per host: the page ids, titles and revision ids the log's requests name."""
    named: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    with log.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            path, host = row["path"], row["host"]
            m = PER_ARTICLE.search(path)
            if m:
                project = m.group(1)
                h = project if project.endswith(".org") else f"{project}.org"
                named[h]["titles"].add(unquote(m.group(2)).replace("_", " "))
                continue
            if "?" not in path:
                continue
            q = parse_qs(path.split("?", 1)[1])
            for key in ("pageids", "titles", "revids"):
                for v in q.get(key, []):
                    named[host][key].update(x for x in v.split("|") if x)
            for v in q.get("ucuser", []):
                named[host]["users"].add(v)
            if "apprefix" in q:
                named[host]["apnamespace"].update(q.get("apnamespace", ["0"]))
    return named


def s1_lines(log: Path) -> dict:
    named = s1_names(log)
    c = Client(
        LOG, limits=Limits(max_calls=300, kinds=("action",)), since=now_utc(), min_interval=1.0
    )
    by_ns: Counter = Counter()
    by_key: Counter = Counter()
    user_pages: list[dict] = []
    missing = 0
    for host, keys in sorted(named.items()):
        for key in ("pageids", "titles", "revids"):
            values = sorted(keys.get(key, set()))
            by_key[key] += len(values)
            for i in range(0, len(values), 50):
                part = values[i : i + 50]
                data = c.action(host, {key: "|".join(part)})
                for p in data["query"].get("pages", []):
                    if p.get("missing") or p.get("invalid"):
                        missing += 1
                        continue
                    by_ns[p["ns"]] += 1
                    if p["ns"] in (2, 3):
                        user_pages.append({"host": host, "title": p["title"]})
    # Is each user page a bot's? The bot group's list, from the page's account name: a bot may
    # be named (decision 10); a person may not, so nothing here is printed or kept but yes/no.
    bot_pages = 0
    for up in user_pages:
        account = up["title"].split(":", 1)[1].split("/", 1)[0]
        data = c.action(
            up["host"],
            {"list": "allusers", "augroup": "bot", "aufrom": account, "auto": account},
        )
        bot_pages += bool(data["query"].get("allusers"))
    ucuser_bots = 0
    for host, keys in named.items():
        for account in keys.get("users", set()):
            data = c.action(
                host, {"list": "allusers", "augroup": "bot", "aufrom": account, "auto": account}
            )
            ucuser_bots += bool(data["query"].get("allusers"))
    out = {
        "hosts": len(named),
        "values_named": dict(by_key),
        "analytics_titles": sum(
            len(k.get("titles", set())) for h, k in named.items() if h.endswith("wikipedia.org")
        ),
        "pages_resolved_by_namespace": {str(k): v for k, v in sorted(by_ns.items())},
        "missing_or_invalid": missing,
        "user_namespace_pages": len(user_pages),
        "user_namespace_pages_of_bots": bot_pages,
        "ucuser_accounts": sum(len(k.get("users", set())) for k in named.values()),
        "ucuser_accounts_bots": ucuser_bots,
        "allpages_namespaces": sorted(
            {n for k in named.values() for n in k.get("apnamespace", ())}
        ),
        "calls": c.used()[0],
        "resolved_at": now_utc(),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "s1_usage_lines_namespaces.json").write_text(json.dumps(out, indent=1))
    return out


def user_names() -> dict:
    """Every Wikipedia's user-namespace names (local, canonical, aliases and gender forms) from
    its siteinfo, merged into the names cache; the cache before is kept in superseded/."""
    import shutil

    from chattagcite import wikis

    cache = Path("data/interim/siteinfo/user_namespaces.json")
    old = json.loads(cache.read_text(encoding="utf-8"))
    aside = cache.parent / "superseded" / f"user_namespaces-{old.get('fetched', 'old')}.json"
    aside.parent.mkdir(parents=True, exist_ok=True)
    if not aside.exists():
        shutil.copyfile(cache, aside)
    c = Client(
        LOG, limits=Limits(max_calls=600, kinds=("action",)), since=now_utc(), min_interval=1.0
    )
    names = dict(old["user_namespaces"])
    eds = wikis.editions(c)
    failed = 0
    for ed in eds:
        if ed.host in names and old.get("source", {}).get(ed.host) == "siteinfo":
            continue
        try:
            data = c.action(ed.host, {"meta": "siteinfo", "siprop": "namespaces|namespacealiases"})
        except Exception:  # a closed or moved wiki: its names stay unknown (fails closed)
            failed += 1
            continue
        q = data["query"]
        got: set[str] = set()
        for ns in (q.get("namespaces") or {}).values():
            if ns.get("id") in (2, 3):
                got.update(x for x in (ns.get("name"), ns.get("canonical")) if x)
        for al in q.get("namespacealiases") or []:
            if al.get("id") in (2, 3) and al.get("alias"):
                got.add(al["alias"])
        names[ed.host] = sorted(got | set(names.get(ed.host, [])))
    out = {
        "fetched": now_utc()[:10],
        "user_namespaces": dict(sorted(names.items())),
        "source": {h: "siteinfo" for h in names},
    }
    cache.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    res = {
        "editions": len(eds),
        "hosts_with_names": len(names),
        "failed": failed,
        "calls": c.used()[0],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "user_names_fetch.json").write_text(json.dumps(res, indent=1))
    return res


def retype_missing() -> dict:
    """Removals the retype left at their old type because a text could not be read.

    The retype (rules v3) chose, on each page it rewrote, the found removals typed
    ``section_removed`` or ``citation_removed``, and the reverts a summary decided; a removal
    whose removing revision or its parent had no readable text kept its type. The pages' lines
    just before the retype give that list again; the API gives, without any text (``ids|sha1``
    only), whether each revision and its parent still exist with a visible checksum, which the
    text needs. Counts only."""
    from chattagcite.linkhistory import BLOCK_TYPES

    lines: dict[tuple[str, int], list[dict]] = defaultdict(list)
    with HISTORY.open(encoding="utf-8") as fh:
        for raw in fh:
            d = json.loads(raw)
            lines[(d["wiki"], d["page_id"])].append(d)
    plan_hosts = {}
    with Path("data/interim/history/plan.jsonl").open(encoding="utf-8") as fh:
        for raw in fh:
            jb = json.loads(raw)
            plan_hosts[(jb["wiki"], jb["page_id"])] = jb["host"]
    need: dict[str, set[int]] = defaultdict(set)
    n_need = 0
    by_rev: dict[tuple[str, int], int] = Counter()
    for key, ls in lines.items():
        idx = [i for i, d in enumerate(ls) if d.get("retyped") == "rules_v3"]
        if not idx or idx[0] == 0:
            continue
        before = ls[idx[0] - 1]
        for r in before.get("results", []):
            if r.get("remove_status") != "found" or not r.get("removed_rev"):
                continue
            t = r.get("removal_type")
            if t in BLOCK_TYPES or (t == "revert" and r.get("summary_revert")):
                host = plan_hosts[key]
                need[host].add(int(r["removed_rev"]))
                by_rev[(host, int(r["removed_rev"]))] += 1
                n_need += 1
    c = Client(
        LOG, limits=Limits(max_calls=600, kinds=("action",)), since=now_utc(), min_interval=1.0
    )

    def probe(host: str, revids: list[int]) -> dict[int, tuple[int, bool]]:
        """revid -> (parent id, readable): the revision exists and its checksum is visible."""
        out: dict[int, tuple[int, bool]] = {}
        for i in range(0, len(revids), 50):
            params = {
                "prop": "revisions",
                "revids": "|".join(map(str, revids[i : i + 50])),
                "rvprop": "ids|sha1",
                "rvslots": "main",
            }
            data = c.action(host, params)
            for page in data.get("query", {}).get("pages", []):
                for rv in page.get("revisions", []):
                    main = rv.get("slots", {}).get("main", {})
                    out[rv["revid"]] = (rv.get("parentid", 0), not main.get("sha1hidden"))
        return out

    unreadable = 0
    why: Counter = Counter()
    by_wiki: Counter = Counter()
    for host, revs in sorted(need.items()):
        got = probe(host, sorted(revs))
        parents = sorted({p for p, _ in got.values() if p})
        pgot = probe(host, parents) if parents else {}
        for rev in revs:
            n = by_rev[(host, rev)]
            if rev not in got:
                why["removing revision gone (deleted page or revision)"] += n
            elif not got[rev][1]:
                why["removing revision's text hidden"] += n
            elif not got[rev][0] or got[rev][0] not in pgot:
                why["parent gone"] += n
            elif not pgot[got[rev][0]][1]:
                why["parent's text hidden"] += n
            else:
                continue
            unreadable += n
            by_wiki[host] += n
    out = {
        "retyped_pages": sum(
            1 for ls in lines.values() if any(d.get("retyped") == "rules_v3" for d in ls)
        ),
        "removals_the_retype_read_again": n_need,
        "kept_old_type_texts_unreadable_now": unreadable,
        "why": dict(why),
        "by_host": dict(by_wiki.most_common()),
        "calls": c.used()[0],
        "note": "read again on " + now_utc()[:10] + "; a text hidden or deleted since the "
        "retype counts here too, so this is an upper bound for the retype's own count",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "retype_missing.json").write_text(json.dumps(out, indent=1))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--extra", nargs="*", default=[])
    q = sub.add_parser("s1-lines")
    q.add_argument("--log", type=Path, required=True)
    sub.add_parser("retype-missing")
    sub.add_parser("user-names")
    args = ap.parse_args()
    if args.cmd == "scan":
        res = scan(args.extra)
    elif args.cmd == "s1-lines":
        res = s1_lines(args.log)
    elif args.cmd == "user-names":
        res = user_names()
    else:
        res = retype_missing()
    print(json.dumps(res, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
