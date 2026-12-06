"""Time to removal with links still present censored (Kaplan-Meier).

A link is followed from the day it was added. It is removed after ``days`` (an event), or it
was still there after ``days`` when last seen (censored: it may be removed later). The share
removed within ``t`` days is one less the Kaplan-Meier survival at ``t``. Removal times tied
with censoring times count the removals first, as is usual.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any


def removed_within(rows: Iterable[tuple[float, bool]], horizons: Iterable[float]) -> dict[str, Any]:
    """``rows``: (days followed, removed?) per link. The share removed within each horizon,
    with the counts behind it."""
    data = sorted(((float(d), bool(e)) for d, e in rows), key=lambda x: (x[0], not x[1]))
    n = len(data)
    if any(d < 0 for d, _ in data):
        raise ValueError("a negative time to removal")
    horizons = sorted(float(h) for h in horizons)
    out: dict[str, Any] = {
        "links": n,
        "removed": sum(e for _, e in data),
        "censored": sum(not e for _, e in data),
    }
    surv = 1.0
    at_risk = n
    i = 0
    shares: dict[str, float | None] = {}
    for h in horizons:
        while i < n and data[i][0] <= h:
            t = data[i][0]
            deaths = 0
            gone = 0
            while i < n and data[i][0] == t:
                deaths += data[i][1]
                gone += 1
                i += 1
            if at_risk and deaths:
                surv *= 1 - deaths / at_risk
            at_risk -= gone
        shares[f"{h:g}"] = 1 - surv if n else None  # unrounded: a reader rounds once
    out["removed_within_days"] = shares
    return out


def type_shares_within(
    removals: Iterable[tuple[float, str]], horizons: Iterable[float], kind: str
) -> dict[str, dict[str, Any]]:
    """Among the links removed within each horizon (days), how many were removed as ``kind``
    (for example ``tag_stripped``), and their share."""
    data = [(float(d), t) for d, t in removals]
    out: dict[str, dict[str, Any]] = {}
    for h in sorted(float(x) for x in horizons):
        within = [t for d, t in data if d <= h]
        n = sum(t == kind for t in within)
        out[f"{h:g}"] = {
            "removed": len(within),
            kind: n,
            "share": n / len(within) if within else None,
        }
    return out
