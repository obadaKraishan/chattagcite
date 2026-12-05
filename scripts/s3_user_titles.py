"""Find, as counts, every title of a page in the user namespaces (2 and 3) written on disk, and
remove them where they were.

    python scripts/s3_user_titles.py scan [--extra DIR ...]   # counts only, nothing printed
    python scripts/s3_user_titles.py redact                   # rewrite the files that hold them

A title can sit in a structured record (a namespace of 2 or 3 next to a non-empty title), in a
tagged URL whose target is a user page (``.../wiki/User:Name?utm_source=...``), in a wikitext
link (``[[User:Name]]``), or in a request's query string. The scan reports how many of each it
finds per file group; it never prints a title. ``redact`` rewrites the raw and working files
that hold one: the title becomes ``[redacted]`` and everything else is kept. A raw file's
rewrite is recorded in its run's manifest.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs

from chattagcite import privacy
from chattagcite.http import now_utc

NAMES_FILE = Path("data/interim/siteinfo/user_namespaces.json")
RAW = Path("data/raw/backfill")
PAGES_DUMP = Path("data/raw/pages_dump")
INTERIM = Path("data/interim")
OUT = Path("data/interim/s3/results")
LOG = Path("data/usage_log.csv")
TEXT_SUFFIXES = {".json", ".jsonl", ".csv", ".md", ".txt", ".log", ".py"}


def names() -> dict[str, frozenset[str]]:
    return privacy.load_names(NAMES_FILE)


def _prefix_regex(nm: dict[str, frozenset[str]]) -> re.Pattern[str]:
    alts = sorted({n for v in nm.values() for n in v if len(n) > 2}, key=len, reverse=True)
    body = "|".join(re.escape(a).replace(r"\ ", r"[ _]") for a in alts)
    return re.compile(rf"(?:\[\[|/wiki/|title=)\s*(?:{body})\s*:\s*[^\[\]\s|&?#]", re.I)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def raw_parquets() -> list[Path]:
    return sorted(RAW.glob("2*/*.parquet")) + sorted(
        (INTERIM / "backfill" / "artifacts").glob("**/*.parquet")
    )


def scan(extra: list[str]) -> dict:
    import pyarrow.parquet as pq

    nm = names()
    out: dict[str, dict] = {}

    # 1. the page extract from the dumps and the API lookups (structured)
    c = Counter()
    for f in sorted(PAGES_DUMP.glob("*/*.parquet")):
        for r in pq.read_table(f).to_pylist():
            c["rows"] += 1
            if r["namespace"] in (2, 3):
                c["user_rows"] += 1
                c["user_rows_with_title"] += bool(r["title"])
    out["raw_pages_dump"] = dict(c)
    c = Counter()
    for f in sorted((INTERIM / "pages").glob("*.jsonl")):
        for line in f.open(encoding="utf-8"):
            e = json.loads(line)
            c["rows"] += 1
            if e.get("ns") in (2, 3):
                c["user_rows"] += 1
                c["user_rows_with_title"] += bool(e.get("title"))
    out["interim_page_lookups"] = dict(c)
    c = Counter()
    for f in sorted((INTERIM / "s1" / "links").glob("*-pages.csv")):
        for r in csv.DictReader(f.open(encoding="utf-8")):
            c["rows"] += 1
            if r["ns"] in ("2", "3"):
                c["user_rows"] += 1
                c["user_rows_with_title"] += bool(r["title"])
    out["interim_s1_page_lookups"] = dict(c)

    # 2. tagged URLs whose target is a user page
    c = Counter()
    hosts: set[str] = set()
    for f in raw_parquets():
        urls = pq.read_table(f, columns=["url"]).column("url").to_pylist()
        hosts |= privacy.wiki_hosts_in(urls)
        n = sum(privacy.is_user_page_url(u, nm) and privacy.REDACTED not in u for u in urls)
        group = "artifact" if "artifacts" in f.parts else "raw"
        c[f"{group}_rows"] += len(urls)
        c[f"{group}_user_page_urls"] += n
        c[f"{group}_files_with_one"] += n > 0
    out["tagged_urls_backfill"] = dict(c)
    out["wiki_hosts_in_urls"] = sorted(hosts)
    c = Counter()
    for f in sorted((INTERIM / "s1" / "links").glob("*wiki-2*.csv")):
        if f.name.endswith("-pages.csv"):
            continue
        for r in csv.DictReader(f.open(encoding="utf-8")):
            c["rows"] += 1
            c["user_page_urls"] += privacy.is_user_page_url(r["url"], nm)
    out["tagged_urls_s1_links"] = dict(c)
    c = Counter()
    cmp = INTERIM / "filter1346" / "compare.jsonl"
    for line in cmp.open(encoding="utf-8"):
        e = json.loads(line)
        c["revisions"] += 1
        if e.get("namespace") in (2, 3):
            c["user_page_revisions"] += 1
            c["user_page_revisions_with_title"] += bool(e.get("title"))
        for a in e.get("added", []):
            c["added_links"] += 1
            if privacy.is_user_page_url(a["url"], nm):
                c[
                    "added_user_page_urls_redacted"
                    if privacy.REDACTED in a["url"]
                    else "added_user_page_urls_with_title"
                ] += 1
    out["filter1346_compare"] = dict(c)
    c = Counter()
    for f in sorted((INTERIM / "tables").glob("*.parquet")):
        t = pq.read_table(f)
        cols = t.column_names
        rows = t.to_pylist()
        if "namespace" in cols and "title" in cols:
            c[f"{f.stem}_user_rows_with_title"] += sum(
                r["namespace"] in (2, 3) and bool(r["title"]) for r in rows
            )
        if "url" in cols:
            c[f"{f.stem}_user_page_urls_with_title"] += sum(
                privacy.is_user_page_url(r["url"], nm) and privacy.REDACTED not in r["url"]
                for r in rows
            )
    out["interim_tables"] = dict(c)

    # 3. wikitext links in the tag descriptions read from the API
    tags = json.loads((INTERIM / "filter1346" / "api_tags.json").read_text(encoding="utf-8"))
    rx = _prefix_regex(nm)
    out["api_tags"] = {
        "tags": len(tags["tags"]),
        "tags_with_user_link": sum(
            bool(rx.search(str(t.get("description", "")) + str(t.get("displayname", ""))))
            for t in tags["tags"]
        ),
    }

    # 4. the usage log's query strings
    c = Counter()
    with LOG.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            path = row["path"]
            if "?" not in path:
                continue
            q = parse_qs(path.split("?", 1)[1])
            for t in q.get("titles", [""])[0].split("|"):
                if t and ":" in t:
                    url = f"https://{row['host']}/wiki/{t}"
                    try:
                        c["titles_user_pages"] += privacy.is_user_page_url(url, nm)
                    except privacy.UnknownNamespaces:
                        # a wiki outside the tagged URLs (mediawiki.org, wikitech...): its
                        # prefix is not a canonical user namespace
                        c["titles_other_wiki_with_prefix"] += 1
            if "ucuser" in q:
                c["ucuser_calls"] += 1
                c["ucuser_bot_named"] += q["ucuser"][0].lower().endswith("bot")
    out["usage_log"] = dict(c)

    # 5. free text: every text file of the project's working folders and of ``extra``
    roots = [INTERIM, Path("docs"), Path("reports"), Path("prompts"), *map(Path, extra)]
    c = Counter()
    for root in roots:
        for dirpath, _, files in os.walk(root, followlinks=True):
            for name in files:
                p = Path(dirpath) / name
                if p.suffix not in TEXT_SUFFIXES or "/pages/" in str(p):
                    continue
                try:
                    text = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                n = len(rx.findall(text))
                c[f"files_scanned:{root}"] += 1
                if n:
                    c[f"matches:{root}/{p.relative_to(root).parts[0]}"] += n
    out["free_text"] = dict(c)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "user_titles_scan.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    return out


def _rewrite_parquet(path: Path, nm: dict[str, frozenset[str]]) -> int:
    import pyarrow as pa
    import pyarrow.parquet as pq

    t = pq.read_table(path)
    urls = t.column("url").to_pylist()
    new = [privacy.redact(u) if privacy.is_user_page_url(u, nm) else u for u in urls]
    n = sum(a != b for a, b in zip(urls, new, strict=True))
    if not n:
        return 0
    idx = t.column_names.index("url")
    t = t.set_column(idx, t.schema.field(idx), pa.array(new, type=pa.string()))
    before = _sha256(path)
    tmp = path.with_name(path.name + ".tmp")
    pq.write_table(t, tmp, compression="zstd")
    path.chmod(0o644)
    tmp.replace(path)
    path.chmod(0o444)
    manifest = path.parent / "manifest.jsonl"
    entry = {
        "wiki": path.stem,
        "run": path.parent.name,
        "status": "privacy_rewrite",
        "rows_redacted": n,
        "parquet_sha256_before": before,
        "parquet_sha256_after": _sha256(path),
        "finished": now_utc(),
        "note": "URLs whose target is a page in a user namespace: the title after the namespace "
        "is replaced by [redacted]; every other value is kept. A privacy exception to "
        "write-once, approved by the maintainer.",
    }
    with manifest.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    return n


def redact() -> dict:
    nm = names()
    c = Counter()
    for f in raw_parquets():
        n = _rewrite_parquet(f, nm)
        group = "artifact" if "artifacts" in f.parts else "raw"
        c[f"{group}_rows_redacted"] += n
        c[f"{group}_files_rewritten"] += n > 0
    cmp = INTERIM / "filter1346" / "compare.jsonl"
    lines = cmp.read_text(encoding="utf-8").splitlines()
    out_lines = []
    for line in lines:
        e = json.loads(line)
        for a in e.get("added", []):
            if privacy.is_user_page_url(a["url"], nm):
                new = privacy.redact(a["url"])
                c["compare_urls_redacted"] += new != a["url"]
                a["url"] = new
        out_lines.append(json.dumps(e, sort_keys=True))
    cmp.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    for f in sorted((INTERIM / "s1" / "links").glob("*wiki-2*.csv")):
        if f.name.endswith("-pages.csv"):
            continue
        rows = list(csv.DictReader(f.open(encoding="utf-8")))
        if not rows:
            continue
        n = 0
        for r in rows:
            if privacy.is_user_page_url(r["url"], nm):
                new = privacy.redact(r["url"])
                n += new != r["url"]
                r["url"] = new
        if n:
            with f.open("w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
            c["s1_links_urls_redacted"] += n
    path = INTERIM / "filter1346" / "api_tags.json"
    tags = json.loads(path.read_text(encoding="utf-8"))
    link = re.compile(r"(\[\[\s*(?:User|User[ _]talk)\s*:)(?!\[redacted\])[^\]|]*", re.I)
    url = re.compile(r"(/wiki/(?:User|User[ _]talk):)[^\s\"'<>|\]#?&]*", re.I)
    for t in tags["tags"]:
        for k in ("description", "displayname"):
            v = t.get(k)
            if not isinstance(v, str):
                continue
            new = link.sub(lambda m: m.group(1) + privacy.REDACTED, v)
            new = url.sub(lambda m: m.group(1) + privacy.REDACTED, new)
            if new != v:
                t[k] = new
                c["api_tags_fields_redacted"] += 1
    path.write_text(json.dumps(tags, indent=1, ensure_ascii=False), encoding="utf-8")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "user_titles_redact.json").write_text(json.dumps(dict(c), indent=1))
    return dict(c)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--extra", nargs="*", default=[])
    sub.add_parser("redact")
    args = ap.parse_args()
    res = scan(args.extra) if args.cmd == "scan" else redact()
    print(json.dumps(res, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
