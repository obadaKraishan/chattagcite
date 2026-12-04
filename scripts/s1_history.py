"""The history of 50 tagged links from the small editions: the revision that added each one,
and, where a link is gone, the revision that removed it.

Facts only: revision ids, timestamps, size changes, edit tags, removal types and call counts.
Page text is read into memory to test for the link and is never written anywhere.

Writes data/interim/s1/history_sample.csv and data/interim/s1/history_summary.json.
"""

from __future__ import annotations

import collections
import csv
import json
import random
from pathlib import Path

from chattagcite import history
from chattagcite.http import default_client

OUT = Path("data/interim/s1")
NEW, OLD = "20261201", "20260301"
# When each table dump completed (the last line of each file, UTC).
JOB_TIME = {
    ("fywiki", NEW): "2026-12-01T13:24:32Z",
    ("kywiki", NEW): "2026-12-01T15:08:16Z",
    ("slwiki", NEW): "2026-12-01T22:46:38Z",
    ("fywiki", OLD): "2026-03-01T15:04:48Z",
    ("kywiki", OLD): "2026-03-01T19:23:43Z",
    ("slwiki", OLD): "2026-03-02T03:56:44Z",
}
WINDOW_START = "2023-01-01T00:00:00Z"
PLAN = {"fywiki": 17, "kywiki": 17, "slwiki": 14}
K = 8


def host(wiki: str) -> str:
    return f"{wiki.removesuffix('wiki')}.wikipedia.org"


def load(wiki: str, run: str) -> list[dict]:
    with (OUT / "links" / f"{wiki}-{run}.csv").open() as fh:
        return list(csv.DictReader(fh))


def pages(wiki: str) -> dict[int, dict]:
    with (OUT / "links" / f"{wiki}-{NEW}+{OLD}-pages.csv").open() as fh:
        return {int(r["page_id"]): r for r in csv.DictReader(fh)}


def sample() -> list[dict]:
    rng = random.Random(20261204)
    chosen = []
    for wiki, n in PLAN.items():
        pg = pages(wiki)
        old_keys = {(r["page_id"], r["url"]) for r in load(wiki, OLD)}
        by_page = collections.defaultdict(list)
        for r in load(wiki, NEW):
            if pg.get(int(r["page_id"]), {}).get("ns") == "0":
                r["in_march"] = (r["page_id"], r["url"]) in old_keys
                by_page[r["page_id"]].append(r)
        one = [rng.choice(v) for _, v in sorted(by_page.items())]
        if wiki == "slwiki":  # keep Copilot and the rarer tags in the sample
            groups = collections.defaultdict(list)
            for r in one:
                groups[r["tags"]].append(r)
            pick = rng.sample(groups["copilot"], 7) + rng.sample(groups["chatgpt"], 6)
            pick += groups.get("perplexity", [])[:1]
        else:
            pick = rng.sample(one, n)
        chosen += pick
    # The links of March that are gone by December (both on deleted pages in this sample).
    new_keys = {(r["page_id"], r["url"]) for r in load("slwiki", NEW)}
    for r in load("slwiki", OLD):
        if (r["page_id"], r["url"]) not in new_keys:
            r["in_march"] = True
            r["gone"] = True
            chosen.append(r)
    return chosen


def main() -> None:
    client = default_client()
    links = sample()
    print("sample:", collections.Counter(r["dbname"] for r in links), len(links))
    results = []
    # Is each link still there now? The latest revision of every sampled page, in one call
    # per edition (page text in memory only).
    current: dict[tuple[str, int], bool | None] = {}
    latest: dict[tuple[str, int], int] = {}
    for wiki in PLAN:
        ids = sorted(
            {int(r["page_id"]) for r in links if r["dbname"] == wiki and not r.get("gone")}
        )
        data = client.action(
            host(wiki),
            {
                "prop": "revisions",
                "pageids": "|".join(map(str, ids)),
                "rvprop": "ids|content",
                "rvslots": "main",
            },
        )
        texts = {}
        for p in data["query"]["pages"]:
            if p.get("missing"):
                texts[p["pageid"]] = None
                continue
            rev = p["revisions"][0]
            latest[(wiki, p["pageid"])] = rev["revid"]
            texts[p["pageid"]] = rev["slots"]["main"].get("content")
        for r in links:
            if r["dbname"] == wiki and not r.get("gone"):
                current[(wiki, int(r["page_id"]))] = None
        for r in links:
            if r["dbname"] == wiki and not r.get("gone"):
                current[(wiki, int(r["page_id"]), r["url"])] = history.has_link(
                    texts.get(int(r["page_id"])), r["url"]
                )
        del texts
    for r in links:
        wiki, pid, url = r["dbname"], int(r["page_id"]), r["url"]
        c_start = client.used()[0]
        row = {
            "dbname": wiki,
            "page_id": pid,
            "url": url,
            "tag": r["tags"],
            "in_march": r["in_march"],
            "status": "",
            "added_revid": "",
            "added_timestamp": "",
            "added_delta": "",
            "added_tags": "",
            "revisions_in_window": "",
            "present_now": "",
            "removed_revid": "",
            "removed_timestamp": "",
            "removed_delta": "",
            "removed_tags": "",
            "removal_type": "",
            "calls": 0,
        }
        if r.get("gone"):
            row.update(status="page_deleted", removal_type="article_deleted")
            results.append(row)
            continue
        run = OLD if r["in_march"] else NEW
        start = WINDOW_START if r["in_march"] else "2026-02-28T00:00:00Z"
        end = JOB_TIME[(wiki, run)]
        revs, _ = history.list_revisions(client, host(wiki), pid, start, end)
        row["revisions_in_window"] = len(revs)
        cache: dict[int, str | None] = {}
        first = {"done": False}

        def probe(idx: list[int], revs=revs, cache=cache, first=first, url=url, wiki=wiki):
            ask = list(idx)
            if not first["done"]:
                ask.append(len(revs) - 1)  # check the snapshot's revision holds the link
                first["done"] = True
            ids = [revs[i].revid for i in ask]
            got = history.contents(client, host(wiki), ids)
            out = {}
            for i in ask:
                out[i] = history.has_link(got.get(revs[i].revid), url)
            if out.get(len(revs) - 1) is False:
                raise LookupError("not in the page source at the snapshot")
            return {i: out[i] for i in idx}

        try:
            if not revs:
                raise LookupError("no revisions in the window")
            idx, _ = history.kary_search(len(revs), probe, k=K)
            if idx is None:
                row["status"] = "hidden_text"
            elif idx == 0 and revs[0].parentid == 0:
                rv = revs[0]  # the page was created with the link
                row.update(
                    status="found_at_creation",
                    added_revid=rv.revid,
                    added_timestamp=rv.timestamp,
                    added_delta=rv.size,
                    added_tags="|".join(rv.tags),
                )
            elif idx == 0 and r["in_march"]:
                row["status"] = "added_before_window"
            else:
                rv = revs[idx]
                row.update(
                    status="found",
                    added_revid=rv.revid,
                    added_timestamp=rv.timestamp,
                    added_delta=rv.delta if rv.delta is not None else "",
                    added_tags="|".join(rv.tags),
                )
        except LookupError as exc:
            row["status"] = str(exc)
        now = current.get((wiki, pid, url))
        row["present_now"] = now
        if now is False and row["status"] == "found":
            after, _ = history.list_revisions(
                client, host(wiki), pid, JOB_TIME[(wiki, NEW)], "2026-12-05T00:00:00Z"
            )
            if after:
                texts: dict[int, str | None] = {}

                def gone(idx: list[int], after=after, texts=texts, url=url, wiki=wiki):
                    got = history.contents(client, host(wiki), [after[i].revid for i in idx])
                    texts.update(got)
                    return {i: history.has_link(got.get(after[i].revid), url) is False for i in idx}

                j, _ = history.kary_search(len(after), gone, k=K)
                if j is not None:
                    rv = after[j]
                    before_id = after[j - 1].revid if j > 0 else rv.parentid
                    both = history.contents(client, host(wiki), [before_id, rv.revid])
                    row.update(
                        removed_revid=rv.revid,
                        removed_timestamp=rv.timestamp,
                        removed_delta=rv.delta if rv.delta is not None else "",
                        removed_tags="|".join(rv.tags),
                        removal_type=history.removal_type(
                            both.get(before_id), both.get(rv.revid), url, rv
                        ),
                    )
                    del both
                texts.clear()
        cache.clear()
        row["calls"] = client.used()[0] - c_start
        results.append(row)
        print(wiki, pid, row["status"], row["added_timestamp"], row["calls"], flush=True)
    with (OUT / "history_sample.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(results[0]))
        w.writeheader()
        w.writerows(results)
    summarize(results)


def median(values: list[int]) -> float | None:
    values = sorted(values)
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


def summarize(results: list[dict]) -> None:
    found = [r for r in results if str(r["status"]).startswith("found")]
    calls = [int(r["calls"]) for r in results]
    summary = {
        "links": len(results),
        "status": dict(collections.Counter(r["status"] for r in results)),
        "present_now": dict(collections.Counter(str(r["present_now"]) for r in results)),
        "removal_type": dict(
            collections.Counter(r["removal_type"] for r in results if r["removal_type"])
        ),
        "calls_total_links": sum(calls),
        "calls_per_link_mean": round(sum(calls) / len(results), 2),
        "calls_per_link": dict(sorted(collections.Counter(calls).items())),
        "revisions_in_window_median": median(
            [int(r["revisions_in_window"]) for r in found if r["revisions_in_window"] != ""]
        ),
        "added_month": dict(
            sorted(collections.Counter(r["added_timestamp"][:7] for r in found).items())
        ),
        "added_tags": dict(
            collections.Counter(t for r in found for t in str(r["added_tags"]).split("|") if t)
        ),
        "added_delta_median": median(
            [int(r["added_delta"]) for r in found if r["added_delta"] != ""]
        ),
        "by_edition": {
            w: dict(collections.Counter(r["status"] for r in results if r["dbname"] == w))
            for w in sorted({r["dbname"] for r in results})
        },
    }
    (OUT / "history_summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    import sys

    if "--summarize" in sys.argv:
        with (OUT / "history_sample.csv").open() as fh:
            summarize(list(csv.DictReader(fh)))
    else:
        main()
