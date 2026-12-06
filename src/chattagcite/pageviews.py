"""Daily page views of one article from the Wikimedia Analytics API (Pageviews, CC0).

One call returns every day of a date range for one article. The client keeps calls at most
60 a minute.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

API = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article"


def url(project: str, title: str, start: str, end: str, agent: str = "user") -> str:
    """The request URL; ``start`` and ``end`` are YYYYMMDD, ``project`` like fy.wikipedia."""
    article = quote(title.replace(" ", "_"), safe="")
    return f"{API}/{project}/all-access/{agent}/{article}/daily/{start}00/{end}00"


def daily(client: Any, project: str, title: str, start: str, end: str) -> list[tuple[str, int]]:
    """(YYYYMMDD, views) for each day with data; an empty list when the API has none."""
    data = client.get_json(url(project, title, start, end))
    if not data:
        return []
    return [(item["timestamp"][:8], int(item["views"])) for item in data.get("items", [])]


def series_done(fetched: dict[str, Any] | None, planned: dict[str, Any]) -> bool:
    """Whether a fetched series answers the plan: it starts no later than the plan's start (a
    history redone since may have found an earlier adding day) and reaches its end (a monthly
    update fetches the new days). Dates are YYYYMMDD."""
    if not fetched or fetched.get("status") == "error":
        return False
    return fetched["start"] <= planned["start"] and fetched.get("end", "") >= planned["end"]
