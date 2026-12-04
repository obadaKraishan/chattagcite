"""The ``externallinks`` files on dumps.wikimedia.org: where they are and how big.

``https://dumps.wikimedia.org/index.json`` holds, for every wiki, the status of each job of its
latest run, with each file's size and checksums. One download of it replaces one status call
per wiki. A run's own ``dumpstatus.json`` gives the same for an older run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from chattagcite.http import Client

BASE = "https://dumps.wikimedia.org"
JOB = "externallinkstable"
_RUN = re.compile(r'href="(\d{8})/"')


@dataclass(frozen=True)
class LinksFile:
    """One wiki's ``externallinks.sql.gz`` in one run."""

    dbname: str
    run: str
    status: str
    size: int | None
    url: str
    sha1: str
    updated: str


def links_file(dbname: str, status: dict[str, Any]) -> LinksFile | None:
    """The ``externallinks`` file from a run's status (``index.json``'s entry or a run's own)."""
    job = status.get("jobs", {}).get(JOB)
    if not job:
        return None
    files = job.get("files", {})
    name = next((n for n in files if n.endswith("externallinks.sql.gz")), None)
    if name is None:
        return LinksFile(dbname, "", job.get("status", ""), None, "", "", job.get("updated", ""))
    info = files[name]
    run = name.split("-")[1] if name.count("-") >= 2 else ""
    return LinksFile(
        dbname=dbname,
        run=run,
        status=job.get("status", ""),
        size=info.get("size"),
        url=BASE + info.get("url", ""),
        sha1=info.get("sha1", ""),
        updated=job.get("updated", ""),
    )


def from_index(index: dict[str, Any]) -> dict[str, LinksFile]:
    """Every wiki's latest ``externallinks`` file, from ``index.json``."""
    out = {}
    for dbname, status in index.get("wikis", {}).items():
        lf = links_file(dbname, status)
        if lf is not None:
            out[dbname] = lf
    return out


def runs(client: Client, dbname: str) -> list[str]:
    """The run dates (YYYYMMDD) listed in a wiki's folder on dumps.wikimedia.org."""
    status, body, _ = client.fetch(f"{BASE}/{dbname}/")
    if status != 200:
        return []
    return sorted(set(_RUN.findall(body.decode("utf-8", "replace"))))


def run_status(client: Client, dbname: str, run: str) -> LinksFile | None:
    """The ``externallinks`` file of one run, from that run's ``dumpstatus.json``."""
    data = client.get_json(f"{BASE}/{dbname}/{run}/dumpstatus.json")
    if data is None:
        return None
    return links_file(dbname, data)
