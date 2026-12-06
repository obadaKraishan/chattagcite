"""English edit filter 1346: its tag, the revisions it tagged, and the tagged links they added.

    python scripts/s2_filter1346.py defs                  # tag definitions and the filter's facts
    python scripts/s2_filter1346.py stream --tag-id N     # change_tag, only that tag's rows
    python scripts/s2_filter1346.py compare               # one compare call per revision
    python scripts/s2_filter1346.py gap                   # the filter's new hits from its log
    python scripts/s2_filter1346.py summary

Facts only: tag ids and names, revision ids, page ids, namespaces, titles outside the user
namespaces, URLs and their hosts. Diffs are read in memory and never written. No request asks
for a user, an edit summary or a filter's private details, and tag descriptions are not asked
(they link to user pages); a tag's display name is kept with any such link redacted.

Each command can run again after a stop: ``gap`` appends only the hits newer than the last
one kept, ``stream`` writes its file under a temporary name and renames it when done (a file
already written is kept), and ``compare`` skips the revisions already compared.

``CHATTAGCITE_CHANGE_TAG_PREFIX_GB`` (the rehearsal only, never the monthly job) reads only
the first part of ``change_tag``: its file is marked partial in the manifest.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from chattagcite import changetag, filteradds, privacy
from chattagcite.backfill import GB, append_manifest, read_manifest
from chattagcite.dumps import BASE
from chattagcite.http import Client, Limits, exit_cleanly_on_term, now_utc

#: The run read (the monthly job passes the new one).
RUN = os.environ.get("CHATTAGCITE_RUN", "20261201")
HOST = "en.wikipedia.org"
OUT = Path("data/interim/filter1346")
RAW = Path("data/raw/filter1346")
LOG = Path("data/usage_log.csv")


INDEX = Path(os.environ.get("CHATTAGCITE_INDEX", "data/raw/dumps-meta/index-20261204.json"))


def file_info(client: Client, job: str) -> dict:
    """A file's facts from index.json (4 Dec 2026), which holds enwiki's 1 Dec run."""
    del client
    status = json.loads(INDEX.read_text())["wikis"]["enwiki"]
    files = status["jobs"][job]["files"]
    name, info = next(iter(files.items()))
    return {"file": name, "url": BASE + info["url"], "size": info["size"], "sha1": info["sha1"]}


def defs(client: Client) -> None:
    info = file_info(client, "changetagdeftable")
    status, body, _ = client.fetch(info["url"])
    if status != 200:
        sys.exit(f"change_tag_def: HTTP {status}")
    import hashlib

    sha_ok = hashlib.sha1(body).hexdigest() == info["sha1"]
    rows = changetag.parse_defs(gzip.decompress(body))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "tag_defs.json").write_text(
        json.dumps({**info, "sha1_ok": sha_ok, "tags": [asdict(r) for r in rows]}, indent=1)
    )
    tags = client.action(
        HOST,
        {
            "list": "tags",
            "tglimit": "max",
            "tgprop": "displayname|hitcount|source|active",
        },
    )["query"]["tags"]
    for t in tags:
        t.pop("description", None)
        if isinstance(t.get("displayname"), str):
            t["displayname"] = privacy.redact_user_links(t["displayname"])
    filt = client.action(
        HOST,
        {
            "list": "abusefilters",
            "abfstartid": "1346",
            "abfendid": "1346",
            "abflimit": "1",
            "abfprop": "id|description|actions|hits|status|private|lastedittime",
        },
    )["query"]["abusefilters"]
    (OUT / "api_tags.json").write_text(json.dumps({"tags": tags, "filter": filt}, indent=1))
    keys = ("ai", "llm", "chatgpt", "citation", "sourced", "generated")
    for t in tags:
        text = (t["name"] + " " + str(t.get("displayname", ""))).lower()
        if any(k in text for k in keys):
            print(json.dumps({k: t.get(k) for k in ("name", "hitcount", "source", "active")}))
    print(json.dumps(filt))
    print(f"{len(rows)} tag definitions; sha1 ok: {sha_ok}")


class Prefix:
    """A file-like object that ends after ``limit`` bytes of ``raw``."""

    def __init__(self, raw, limit: int) -> None:
        self.raw = raw
        self.left = limit

    def read(self, n: int = -1) -> bytes:
        if self.left <= 0:
            return b""
        want = self.left if n is None or n < 0 else min(n, self.left)
        data = self.raw.read(want)
        self.left -= len(data)
        return data


def stream(
    client: Client, tag_id: int, sha1: str = "", size: int = 0, prefix_bytes: int = 0
) -> None:
    """Stream change_tag; ``sha1`` and ``size`` override index.json (a re-published file).
    ``prefix_bytes`` reads only that many bytes of it (a rehearsal): the file is partial."""
    info = file_info(client, "changetagstable")
    if sha1:
        info.update(sha1=sha1, size=size, source="the run's dumpstatus.json and a HEAD request")
    dest = RAW / f"enwiki-{RUN}-change_tag-{tag_id}.parquet"
    if dest.exists():
        print(f"{dest.name} is already written: nothing to do")
        return
    stats = changetag.TagStats()
    started = now_utc()
    if prefix_bytes:
        with client.stream(info["url"]) as src:
            rows = list(changetag.filter_tag(Prefix(src, prefix_bytes), tag_id, stats))
    else:
        with client.stream(info["url"], expected_size=info["size"]) as src:
            rows = list(changetag.filter_tag(src, tag_id, stats))
    ok = stats.sha1 == info["sha1"] and stats.compressed_bytes == info["size"]
    entry = {
        **info,
        "tag_id": tag_id,
        "started": started,
        "finished": now_utc(),
        "sha1_computed": stats.sha1,
        "sha1_ok": ok,
        "bytes": stats.compressed_bytes,
        "rows_total": stats.rows_total,
        "rows_kept": len(rows),
        "rows_with_rev": sum(r.rev_id is not None for r in rows),
        "fallbacks": stats.fallbacks,
        "columns": list(stats.columns),
        "dump_completed": stats.dump_completed,
        "seconds": round(stats.seconds, 1),
        "mb_per_s": round(stats.compressed_bytes / 1e6 / stats.seconds, 2),
    }
    if prefix_bytes:
        entry["partial"] = f"the first {stats.compressed_bytes:,} bytes only (a rehearsal)"
    elif not ok:
        append_manifest(RAW / "manifest.jsonl", entry)
        sys.exit("SHA-1 or size did not match; nothing written")
    import pyarrow as pa
    import pyarrow.parquet as pq

    table = pa.Table.from_pylist(
        [asdict(r) for r in rows],
        schema=pa.schema(
            [
                ("ct_id", pa.int64()),
                ("rc_id", pa.int64()),
                ("log_id", pa.int64()),
                ("rev_id", pa.int64()),
            ]
        ),
    )
    tmp = dest.with_name(dest.name + ".part")
    pq.write_table(table, tmp, compression="zstd")
    append_manifest(RAW / "manifest.jsonl", entry)
    tmp.rename(dest)
    dest.chmod(0o444)
    print(json.dumps(entry))


def change_tag_revs() -> set[int]:
    """Revision ids of the tag's rows in change_tag (empty until that file is streamed)."""
    import pyarrow.parquet as pq

    files = sorted(RAW.glob(f"enwiki-{RUN}-change_tag-*.parquet"))
    if not files:
        return set()
    col = pq.read_table(files[0], columns=["rev_id"]).column("rev_id").to_pylist()
    return {r for r in col if r is not None}


def abuselog_revs() -> set[int]:
    """Revision ids of the filter's hits in its public log (log-only hits included)."""
    return {h["revid"] for h in read_manifest(OUT / "abuselog.jsonl") if h.get("revid")}


def rev_ids() -> list[int]:
    """Every revision to check: the log's and change_tag's, together."""
    return sorted(abuselog_revs() | change_tag_revs())


def compare(client: Client) -> None:
    progress = OUT / "compare.jsonl"
    done = {
        e["rev_id"]
        for e in read_manifest(progress)
        if e["status"] in ("ok", "created", "not_public")
    }
    todo = [r for r in rev_ids() if r not in done]
    print(f"{len(done)} done, {len(todo)} to go", flush=True)
    for i, rev in enumerate(todo, 1):
        result = filteradds.check_revision(client, HOST, rev)
        append_manifest(progress, {**asdict(result), "checked": now_utc()})
        if i % 500 == 0:
            print(f"{i} of {len(todo)} at {now_utc()}", flush=True)


#: The abuse log's fields kept: never ``user``, ``title`` or ``details``.
ABUSELOG_PROP = "ids|revid|timestamp|action|result|hidden"
KEEP = ("id", "filter_id", "revid", "timestamp", "action", "result", "hidden")


def gap(client: Client) -> None:
    """The hits of filter 1346 from its public log (500 a call), ids and results only: every
    hit the first time, then only those from the last hit kept on. The new hits are appended
    in one write at the end, so a run stopped before has written nothing."""
    path = OUT / "abuselog.jsonl"
    have = read_manifest(path)
    ids = {h.get("id") for h in have}
    last = max((h["timestamp"] for h in have if h.get("timestamp")), default="")
    params = {
        "list": "abuselog",
        "aflfilter": "1346",
        "afllimit": "max",
        "aflprop": ABUSELOG_PROP,
        "afldir": "newer",
    }
    if last:
        params["aflstart"] = last  # the hits at that second again, skipped by id
    new: list[dict] = []
    calls = 0
    while True:
        data = client.action(HOST, params)
        calls += 1
        for e in data.get("query", {}).get("abuselog", []):
            if e.get("id") not in ids:
                new.append({k: e.get(k) for k in KEEP})
                ids.add(e.get("id"))
        if "continue" not in data:
            break
        params = {**params, **data["continue"]}
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(x) + "\n" for x in new))
    since = last or "the start"
    print(f"{len(new)} new hits in {calls} calls ({len(have)} kept before, from {since})")


def gap_summary() -> dict:
    """The hits against the tagged revisions in change_tag."""
    hits = read_manifest(OUT / "abuselog.jsonl")
    revs = change_tag_revs()
    with_rev = [h for h in hits if h.get("revid")]
    out = {
        "hits": len(hits),
        "hits_with_revision": len(with_rev),
        "hits_without_revision": len(hits) - len(with_rev),
        "hit_revisions_in_change_tag": sum(h["revid"] in revs for h in with_rev),
        "hit_revisions_not_in_change_tag": sum(h["revid"] not in revs for h in with_rev),
        "change_tag_revisions": len(revs),
        "change_tag_revisions_without_hit": len(revs - {h["revid"] for h in with_rev}),
        "results": dict(Counter(str(h.get("result")) for h in hits)),
        "actions": dict(Counter(str(h.get("action")) for h in hits)),
        "hidden": dict(Counter(str(h.get("hidden")) for h in hits)),
        "first_hit": min((h["timestamp"] for h in hits), default=""),
        "first_tag_result": min(
            (h["timestamp"] for h in hits if "tag" in str(h.get("result"))), default=""
        ),
        "hits_by_month": dict(sorted(Counter(h["timestamp"][:7] for h in hits).items())),
        "hits_without_revision_by_month": dict(
            sorted(Counter(h["timestamp"][:7] for h in hits if not h.get("revid")).items())
        ),
    }
    print(json.dumps(out, indent=1))
    return out


def summary() -> dict:
    latest: dict[int, dict] = {}
    for e in read_manifest(OUT / "compare.jsonl"):
        latest[e["rev_id"]] = e
    status = Counter(e["status"] for e in latest.values())
    adding = [e for e in latest.values() if e.get("added")]
    by_month = Counter(e["timestamp"][:7] for e in adding)
    links = Counter(e["timestamp"][:7] for e in adding for _ in e["added"])
    tags = Counter(a["tag"] for e in adding for a in e["added"])
    ns = Counter(e.get("namespace") for e in latest.values())
    out = {
        "revisions": len(latest),
        "status": dict(status),
        "revisions_adding_tagged_links": len(adding),
        "tagged_links_added": sum(len(e["added"]) for e in adding),
        "by_month_revisions": dict(sorted(by_month.items())),
        "by_month_links": dict(sorted(links.items())),
        "tags": dict(tags),
        "namespaces": {str(k): v for k, v in sorted(ns.items(), key=lambda x: str(x[0]))},
    }
    print(json.dumps(out, indent=1))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["defs", "stream", "compare", "gap", "gap-summary", "summary"])
    ap.add_argument("--tag-id", type=int)
    ap.add_argument("--sha1", default="", help="the file's SHA-1 from the run's status")
    ap.add_argument("--size", type=int, default=0, help="the file's size from a HEAD request")
    ap.add_argument("--per-minute", type=float, default=60)
    ap.add_argument("--since", required=False, default="", help="the session's start (UTC)")
    ap.add_argument("--max-action-calls", type=int, default=30_000)
    args = ap.parse_args()
    exit_cleanly_on_term()
    interval = 60.0 / args.per_minute
    if args.cmd == "summary":
        summary()
        return 0
    if args.cmd == "gap-summary":
        gap_summary()
        return 0
    if args.cmd == "stream":
        cap = int(float(os.environ.get("CHATTAGCITE_CHANGE_TAG_GB", "7")) * GB)
        limits = Limits(max_calls=10, max_bytes=cap, max_file_bytes=cap, kinds=("dumps",))
        client = Client(LOG, limits=limits, since=now_utc(), min_interval=interval)
        if args.tag_id is None:
            sys.exit("--tag-id is needed")
        prefix = int(float(os.environ.get("CHATTAGCITE_CHANGE_TAG_PREFIX_GB", "0") or 0) * GB)
        stream(client, args.tag_id, args.sha1, args.size, prefix)
        return 0
    # the calls count from --since (the monthly run's start), or from now
    since = args.since or now_utc()
    limits = Limits(max_calls=args.max_action_calls, kinds=("action",))
    client = Client(LOG, limits=limits, since=since, min_interval=interval, respect_quiet=True)
    if args.cmd == "defs":
        defs(client)
    elif args.cmd == "gap":
        gap(client)
    else:
        compare(client)
    return 0


if __name__ == "__main__":
    sys.exit(main())
