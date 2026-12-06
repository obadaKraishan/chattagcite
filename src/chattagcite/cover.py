"""The dataset's cover, drawn from its own links.

Lifelines: each dated English article link lives from the day it was added to the day it was
removed, or to the last day for a link still there, stacked by adding day (the earliest at the
top). About 27 links share a pixel row, so each pixel shows the share of its row's links that
are in their article that day (the strength of the color), and of those, the share later
removed (ink) or still there (soft grey). Links removed within hours or days show as a thin
dark edge along the diagonal; the color fades to the right as links leave.
Both the links the monthly snapshots hold and the English edit filter's links that no snapshot
holds are drawn; no page is named.

The family of covers: 1600 by 800 pixels, ground ``#F3EEE3``, ink ``#1E2228``, grey ``#5F646D``,
soft ``#9C978D``, type Inter (SIL Open Font License 1.1; taken from its official release, not
kept in this repository). Two files:

- ``chattagcite_kaggle.png``: the picture alone, no text (tracked in ``assets/``);
- ``chattagcite_cover.png``: with the name, a one-line caption and a source line (the card
  shows it; built into the pack).

matplotlib (a development dependency) does the drawing.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

WIDTH, HEIGHT, DPI = 1600, 800, 100
GROUND, INK, GREY, SOFT = "#F3EEE3", "#1E2228", "#5F646D", "#9C978D"
FONT_FILES = ("Inter-Regular.ttf", "Inter-SemiBold.ttf")


@dataclass(frozen=True)
class Life:
    start: date
    end: date
    removed: bool


def lives(tables_dir: Path, last: date) -> list[Life]:
    """Every dated English article link: the snapshot links, and the filter route's links that
    no snapshot holds (added and removed between two dumps)."""
    out = []
    links = pq.read_table(tables_dir / "links.parquet").to_pylist()
    for r in links:
        if r["wiki"] != "enwiki" or r["namespace"] != 0 or r["added_at"] is None:
            continue
        a = r["added_at"].date()
        if r["status"] == "gone" and r["removed_at"] is not None:
            out.append(Life(a, r["removed_at"].date(), True))
        elif r["status"] == "present":
            out.append(Life(a, last, False))
    filt = pq.read_table(tables_dir / "enwiki_filter_additions.parquet").to_pylist()
    for r in filt:
        if r["namespace"] != 0 or r["reached_snapshot"] is not False:
            continue
        if r["remove_status"] == "found" and r["removed_at"] is not None:
            out.append(Life(r["timestamp"].date(), r["removed_at"].date(), True))
    out = [x for x in out if x.end >= x.start]
    out.sort(key=lambda x: (x.start, x.end))
    return out


def _rgb(hex_color: str) -> tuple[float, float, float]:
    return tuple(int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]


def lifelines(items: list[Life], first: date, span: int, rows: int) -> Any:
    """An image, one pixel row per group of links by adding day (the earliest at the top) and
    one column per day: how many of the group are in their article that day (the strength of
    the color), and of those, how many are later removed (ink) or still there (soft)."""
    import numpy as np

    n = len(items)
    alive = np.zeros((rows, span + 2))
    later_removed = np.zeros((rows, span + 2))
    size = np.zeros(rows)
    for i, it in enumerate(items):
        b = i * rows // n
        a, e = (it.start - first).days, min((it.end - first).days, span) + 1
        if a > span:
            continue
        size[b] += 1
        alive[b, a] += 1
        alive[b, e] -= 1
        if it.removed:
            later_removed[b, a] += 1
            later_removed[b, e] -= 1
    alive = np.cumsum(alive, axis=1)[:, : span + 1]
    later_removed = np.cumsum(later_removed, axis=1)[:, : span + 1]
    share = np.divide(alive, size[:, None], out=np.zeros_like(alive), where=size[:, None] > 0)
    dark = np.divide(later_removed, alive, out=np.zeros_like(alive), where=alive > 0)
    ink, soft, ground = (np.array(_rgb(c)) for c in (INK, SOFT, GROUND))
    color = dark[..., None] * ink + (1 - dark[..., None]) * soft
    strength = np.clip(share, 0, 1)[..., None] ** 0.6
    return strength * color + (1 - strength) * ground


def _fonts(font_dir: Path | None) -> tuple[str, str]:
    if font_dir is None:
        return "DejaVu Sans", "DejaVu Sans"
    from matplotlib import font_manager

    found = []
    for name in FONT_FILES:
        hits = sorted(font_dir.rglob(name))
        if not hits:
            raise FileNotFoundError(f"{name} is not under {font_dir}")
        font_manager.fontManager.addfont(str(hits[0]))
        found.append(font_manager.FontProperties(fname=str(hits[0])).get_name())
    return found[0], found[1]


def draw(
    path: Path,
    items: list[Life],
    first: date,
    last: date,
    with_text: bool,
    font_dir: Path | None = None,
    caption: str = "",
    source: str = "",
) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    regular, semibold = _fonts(font_dir)
    fig = plt.figure(figsize=(WIDTH / DPI, HEIGHT / DPI), dpi=DPI, facecolor=GROUND)
    box = [0.05, 0.13, 0.90, 0.60] if with_text else [0.04, 0.06, 0.92, 0.88]
    ax = fig.add_axes(box)
    ax.set_facecolor(GROUND)
    ax.axis("off")
    span = max((last - first).days, 1)
    rows = max(1, round(box[3] * HEIGHT))
    ax.imshow(
        lifelines(items, first, span, rows),
        aspect="auto",
        interpolation="antialiased",
        extent=(0, span + 1, 0, rows),
        origin="upper",
    )
    ax.set_xlim(0, span + 1)
    ax.set_ylim(0, rows)
    if with_text:
        fig.text(
            0.05, 0.885, "ChatTagCite", fontsize=44, color=INK, fontfamily=semibold, va="center"
        )
        line = fig.text(
            0.05, 0.80, caption, fontsize=17, color=GREY, fontfamily=regular, va="center"
        )
        renderer = fig.canvas.get_renderer()
        size = line.get_fontsize()
        while line.get_window_extent(renderer).width > 0.9 * WIDTH and size > 10:
            size -= 0.5
            line.set_fontsize(size)
        fig.text(0.05, 0.045, source, fontsize=12.5, color=SOFT, fontfamily=regular, va="center")
        for year in range(first.year + 1, last.year + 1):
            pos = box[0] + box[2] * (date(year, 1, 1) - first).days / (span + 1)
            fig.text(
                pos,
                0.105,
                str(year),
                fontsize=11,
                color=GREY,
                fontfamily=regular,
                ha="center",
                va="center",
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=DPI, facecolor=GROUND, metadata={"Software": None})
    plt.close(fig)
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Draw the two covers from the tables.")
    ap.add_argument("--tables", type=Path, default=Path("data/interim/tables"))
    ap.add_argument("--fonts", type=Path, default=Path("data/interim/fonts"))
    ap.add_argument("--out", type=Path, default=Path("data/interim/cover"))
    ap.add_argument("--last", default="2026-12-01")
    args = ap.parse_args(argv)
    last = date.fromisoformat(args.last)
    items = lives(args.tables, last)
    first = date(min(i.start for i in items).year, min(i.start for i in items).month, 1)
    caption = (
        f"{len(items):,} chatbot-tagged links in English Wikipedia articles, stacked by the day "
        "each was added: dark for links later removed, grey for links still there"
    )
    source = (
        "Source: Wikipedia's monthly dumps, English edit filter 1346 and page histories, to "
        f"{last:%-d %B %Y}. Data: CC0 1.0. Type: Inter."
    )
    draw(args.out / "chattagcite_kaggle.png", items, first, last, False, args.fonts)
    draw(args.out / "chattagcite_cover.png", items, first, last, True, args.fonts, caption, source)
    print(
        f"{len(items):,} lines from {first} to {last}; "
        f"{sum(i.removed for i in items):,} removed; {datetime.now(timezone.utc):%H:%M:%SZ}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
