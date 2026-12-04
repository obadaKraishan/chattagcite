"""Page views for 20 tagged articles of the history sample, daily from each link's appearance
to 3 December 2026. Writes data/interim/s1/pageviews_summary.json (aggregates only).
"""

from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path

from chattagcite.http import default_client
from chattagcite.pageviews import daily

OUT = Path("data/interim/s1")
END = "20261203"


def main() -> None:
    with (OUT / "history_sample.csv").open() as fh:
        rows = [r for r in csv.DictReader(fh) if r["status"].startswith("found")]
    titles = {}
    for wiki in ("fywiki", "kywiki", "slwiki"):
        with (OUT / "links" / f"{wiki}-20261201+20260301-pages.csv").open() as fh:
            for r in csv.DictReader(fh):
                titles[(wiki, r["page_id"])] = r["title"]
    picked = rows[::2][:20] if len(rows) >= 40 else rows[:20]
    client = default_client()
    calls0 = client.used()[0]
    per = []
    for r in picked:
        project = f"{r['dbname'].removesuffix('wiki')}.wikipedia"
        start = r["added_timestamp"][:10].replace("-", "")
        series = daily(client, project, titles[(r["dbname"], r["page_id"])], start, END)
        views = [v for _, v in series]
        per.append(
            {
                "days": len(series),
                "views": sum(views),
                "per_day": round(sum(views) / len(series), 2) if series else 0,
            }
        )
    calls = client.used()[0] - calls0
    summary = {
        "articles": len(per),
        "calls": calls,
        "days_total": sum(p["days"] for p in per),
        "views_total": sum(p["views"] for p in per),
        "views_per_article_median": statistics.median(p["views"] for p in per),
        "views_per_day_median": statistics.median(p["per_day"] for p in per),
        "articles_with_no_data": sum(1 for p in per if p["days"] == 0),
        "end": END,
    }
    (OUT / "pageviews_summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
