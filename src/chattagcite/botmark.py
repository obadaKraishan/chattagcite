"""Whether the account that made a removing edit is a bot: yes, no or unknown.

    python -m chattagcite.botmark plan                     # no request: what is left, the calls
    python -m chattagcite.botmark run --since ISO [--max-action-calls N]
    python -m chattagcite.botmark shares                   # no request: shares from the tables

**What is read.** For every dated removal (a removing revision found by the history), the
removing revision is asked for by its id with ``prop=revisions&revids=…&rvprop=ids|user`` (50
revisions a call, one edition at a time). The edit's user is read in memory, matched against the
edition's bot group (``list=allusers&augroup=bot``) and the global bot group
(``list=globalallusers&agugroup=global-bot`` on Meta), and dropped: only ``yes``, ``no`` or
``unknown`` is kept, beside the revision id. No request names a user or a user id; nothing else
about a user is written, logged or printed.

- a user hidden by revision deletion, or a revision that cannot be read (deleted, or on a
  deleted page): ``unknown``;
- an IP address or a temporary account: ``no`` (neither can be in a bot group);
- an account in the edition's or the global bot group: ``yes``; any other account: ``no``.

**Membership now.** The bot groups are read when the marks are made (the lists' day is kept with
each mark), not at the time of the edit: an account flagged since counts as a bot, one whose flag
was removed does not. The stream job's mark (``by_bot``) is the edit's own flag at the time of
the edit.

The bot lists are kept, a file a day (``data/interim/siteinfo/bots/<day>.json``): bot accounts
are software, not people. The marks are kept in ``data/interim/history/bot_marks.jsonl``
(appended, one line per revision; a later line replaces an earlier one), and the bot accounts
with the most removals of each type only as counts (``bot_accounts.json``). The monthly job
marks each month's new removals, with the lists read again that month. ``run`` exits 3 when its
budget stops it (the next night goes on).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from chattagcite.backfill import read_manifest
from chattagcite.http import BudgetExceeded, Client, Limits, exit_cleanly_on_term, now_utc

HISTORY = Path("data/interim/history/results.jsonl")
MARKS = Path("data/interim/history/bot_marks.jsonl")
ACCOUNTS = Path("data/interim/history/bot_accounts.json")
BOT_LISTS = Path("data/interim/siteinfo/bots")
EDITIONS = Path("data/interim/s1/editions.csv")
META = "meta.wikimedia.org"
BATCH = 50
MARK_VALUES = ("yes", "no", "unknown")


@dataclass(frozen=True)
class Removal:
    """One link's removal: the edition, the removing revision and the removal type."""

    wiki: str
    rev: int
    key: str
    removal_type: str


def removals(history: Path = HISTORY) -> list[Removal]:
    """Every dated removal in the history (a page's latest line replaces its earlier ones)."""
    latest: dict[tuple[str, int], dict[str, Any]] = {}
    for line in read_manifest(history):
        latest[(line["wiki"], line["page_id"])] = line
    out = []
    for (wiki, _), line in sorted(latest.items()):
        for r in line.get("results", []):
            if r.get("remove_status") == "found" and r.get("removed_rev"):
                out.append(
                    Removal(wiki, int(r["removed_rev"]), r["key"], r.get("removal_type") or "")
                )
    return out


def read_marks(path: Path = MARKS) -> dict[tuple[str, int], str]:
    """Each revision's mark (a later line replaces an earlier one)."""
    return {(e["wiki"], int(e["rev"])): e["removed_by_bot"] for e in read_manifest(path)}


def to_mark(
    revisions: Iterable[Removal], marks: dict[tuple[str, int], str]
) -> dict[str, list[int]]:
    """The revisions not yet marked, by edition."""
    out: dict[str, set[int]] = defaultdict(set)
    for r in revisions:
        if (r.wiki, r.rev) not in marks:
            out[r.wiki].add(r.rev)
    return {w: sorted(v) for w, v in sorted(out.items())}


def calls_needed(todo: dict[str, list[int]], lists_read: set[str]) -> int:
    """At least: the revision batches, one bot list per edition not read yet, and the global
    list (more when a list has over 500 names)."""
    batches = sum(-(-len(v) // BATCH) for v in todo.values())
    lists = len([w for w in todo if w not in lists_read]) + (0 if "global" in lists_read else 1)
    return batches + lists if todo else 0


def hosts(path: Path = EDITIONS) -> dict[str, str]:
    with path.open(newline="", encoding="utf-8") as fh:
        return {r["dbname"]: r["host"] for r in csv.DictReader(fh)}


class BotLists:
    """The bot groups' names, read once a day and kept (``<day>.json``)."""

    def __init__(self, folder: Path = BOT_LISTS, day: str = "") -> None:
        self.day = day or datetime.now(timezone.utc).date().isoformat()
        self.path = folder / f"{self.day}.json"
        self.data: dict[str, list[str]] = {}
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))["groups"]

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        body = {"read_on": self.day, "groups": dict(sorted(self.data.items()))}
        tmp.write_text(json.dumps(body, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.path)

    def _names(
        self, client: Any, host: str, params: dict[str, str], key: str, cont: str
    ) -> list[str]:
        names: list[str] = []
        while True:
            data = client.action(host, params)
            names += [u["name"] for u in data.get("query", {}).get(key, []) if u.get("name")]
            if "continue" not in data:
                return sorted(set(names))
            params = {**params, cont: data["continue"][cont]}

    def global_bots(self, client: Any) -> frozenset[str]:
        if "global" not in self.data:
            self.data["global"] = self._names(
                client,
                META,
                {"list": "globalallusers", "agugroup": "global-bot", "agulimit": "max"},
                "globalallusers",
                "agufrom",
            )
            self._save()
        return frozenset(self.data["global"])

    def edition_bots(self, client: Any, wiki: str, host: str) -> frozenset[str]:
        if wiki not in self.data:
            self.data[wiki] = self._names(
                client,
                host,
                {"list": "allusers", "augroup": "bot", "aulimit": "max"},
                "allusers",
                "aucontinue",
            )
            self._save()
        return frozenset(self.data[wiki])


def mark_revisions(
    client: Any, host: str, revids: list[int], bots: frozenset[str]
) -> tuple[dict[int, tuple[str, str]], dict[int, str]]:
    """Each revision's mark and, for an unknown one, why; and, for a revision made by a bot,
    the bot's name (bot accounts only: no other name leaves this function)."""
    out: dict[int, tuple[str, str]] = {}
    bot_of: dict[int, str] = {}
    for i in range(0, len(revids), BATCH):
        chunk = revids[i : i + BATCH]
        data = client.action(
            host, {"prop": "revisions", "revids": "|".join(map(str, chunk)), "rvprop": "ids|user"}
        )
        for page in data.get("query", {}).get("pages", []):
            for r in page.get("revisions", []):
                rev = int(r["revid"])
                user = r.pop("user", None)
                if r.get("userhidden"):
                    out[rev] = ("unknown", "the user is hidden")
                elif r.get("anon") or r.get("temp") or user is None:
                    out[rev] = ("no", "") if user is not None else ("unknown", "no user given")
                elif user in bots:
                    out[rev] = ("yes", "")
                    bot_of[rev] = user
                else:
                    out[rev] = ("no", "")
                del user
        for rev in chunk:
            out.setdefault(rev, ("unknown", "the revision cannot be read"))
    return out, bot_of


def mark_line(wiki: str, rev: int, mark: str, why: str, day: str) -> dict[str, Any]:
    line: dict[str, Any] = {"wiki": wiki, "rev": rev, "removed_by_bot": mark, "lists_read": day}
    if why:
        line["why"] = why
    return line


def run(
    client: Any,
    revisions: list[Removal],
    where: dict[str, str],
    lists: BotLists,
    marks_path: Path = MARKS,
    accounts_path: Path = ACCOUNTS,
) -> dict[str, Any]:
    """Mark every removing revision not yet marked; return what was done. The bot accounts'
    removals (links) are added up by edition, account and removal type."""
    todo = to_mark(revisions, read_marks(marks_path))
    types: dict[tuple[str, int], Counter] = defaultdict(Counter)
    for r in revisions:
        types[(r.wiki, r.rev)][r.removal_type] += 1
    accounts: dict[str, dict[str, dict[str, int]]] = (
        json.loads(accounts_path.read_text(encoding="utf-8")) if accounts_path.exists() else {}
    )
    done: Counter = Counter()
    stopped = ""
    try:
        global_bots = lists.global_bots(client)
        for wiki, revids in todo.items():
            bots = global_bots | lists.edition_bots(client, wiki, where[wiki])
            got, bot_of = mark_revisions(client, where[wiki], revids, bots)
            for rev, name in bot_of.items():
                acc = accounts.setdefault(wiki, {}).setdefault(name, {})
                for kind, n in types[(wiki, rev)].items():
                    acc[kind] = acc.get(kind, 0) + n
            lines = "".join(
                json.dumps(mark_line(wiki, rev, m, why, lists.day), sort_keys=True) + "\n"
                for rev, (m, why) in sorted(got.items())
            )
            # an edition's marks and its bots' counts are written together, after its calls
            marks_path.parent.mkdir(parents=True, exist_ok=True)
            with marks_path.open("a", encoding="utf-8") as fh:
                fh.write(lines)
            tmp = accounts_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(accounts, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            tmp.replace(accounts_path)
            done.update(m for m, _ in got.values())
    except BudgetExceeded as exc:
        print(f"Stopped: {exc}", flush=True)
        stopped = "cap"
    return {"marked": dict(done), "editions": len(todo), "stopped": stopped}


# -- the shares, from the tables ----------------------------------------------------------------

#: Editions whose stripped tags are reported on their own (their stripped shares are 78 to 89%
#: and no bot approval there mentions tracking parameters).
OWN_POOLS = ("hewiki", "ukwiki", "idwiki")


def shares(links: list[dict[str, Any]], filt: list[dict[str, Any]]) -> dict[str, Any]:
    """The marks of the dated removals by pool and removal type, with counts."""
    rows: list[tuple[str, str, str]] = []
    for r in filt:
        if r.get("removed_rev_id") is not None and not r.get("reached_snapshot"):
            rows.append(
                (
                    "enwiki filter route",
                    r["removal_type"] or "unknown",
                    r.get("removed_by_bot") or "not marked",
                )
            )
    for r in links:
        if r.get("removed_rev_id") is None:
            continue
        pool = r["wiki"] if r["wiki"] in OWN_POOLS else "snapshot editions (others)"
        rows.append((pool, r["removal_type"] or "unknown", r.get("removed_by_bot") or "not marked"))
    out: dict[str, Any] = {}
    for pool in [*sorted({p for p, _, _ in rows}), "all"]:
        sel = [x for x in rows if pool == "all" or x[0] == pool]
        by_type: dict[str, Any] = {}
        for kind in [*sorted({t for _, t, _ in sel}), "all types"]:
            c = Counter(m for _, t, m in sel if kind == "all types" or t == kind)
            known = c["yes"] + c["no"]
            by_type[kind] = {
                "removals": sum(c.values()),
                **{m: c[m] for m in (*MARK_VALUES, "not marked") if c[m]},
                "bot_share_of_known": c["yes"] / known if known else None,
            }
        out[pool] = by_type
    return out


def top_bots(accounts: dict[str, dict[str, dict[str, int]]], kind: str, n: int = 10) -> list:
    """The bot accounts with the most removals of one type, by count (bots may be named)."""
    c: Counter = Counter()
    for wiki, bots in accounts.items():
        for name, kinds in bots.items():
            if kinds.get(kind):
                c[(wiki, name)] += kinds[kind]
    return [{"wiki": w, "bot": b, "removals": k} for (w, b), k in c.most_common(n)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan")
    r = sub.add_parser("run")
    r.add_argument("--since", default="")
    r.add_argument("--max-action-calls", type=int, default=1500)
    sh = sub.add_parser("shares")
    sh.add_argument("--tables", type=Path, default=Path("data/interim/tables"))
    sh.add_argument("--out", type=Path, default=Path("data/interim/s4/results/bot_shares.json"))
    args = ap.parse_args(argv)
    exit_cleanly_on_term()
    if args.cmd == "shares":
        from chattagcite.tables import read

        out = {
            "shares": shares(
                read(args.tables / "links.parquet"),
                read(args.tables / "enwiki_filter_additions.parquet"),
            ),
            "tag_stripped_top_bots": top_bots(
                json.loads(ACCOUNTS.read_text(encoding="utf-8")) if ACCOUNTS.exists() else {},
                "tag_stripped",
            ),
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(out["shares"]["all"]["all types"]))
        return 0
    revisions = removals()
    lists = BotLists()
    todo = to_mark(revisions, read_marks())
    need = calls_needed(todo, set(lists.data))
    print(
        json.dumps(
            {
                "dated_removals": len(revisions),
                "revisions": len({(x.wiki, x.rev) for x in revisions}),
                "to_mark": sum(map(len, todo.values())),
                "editions": len(todo),
                "calls_at_least": need,
            }
        )
    )
    if args.cmd == "plan":
        return 0
    client = Client(
        "data/usage_log.csv",
        limits=Limits(max_calls=args.max_action_calls, kinds=("action",)),
        since=args.since or now_utc(),
        respect_quiet=True,
    )
    result = run(client, revisions, hosts(), lists)
    print(json.dumps(result))
    return 3 if result["stopped"] else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
