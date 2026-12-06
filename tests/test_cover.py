from datetime import date
from pathlib import Path

import pytest

from chattagcite import cover, release

pytest.importorskip("matplotlib")


def test_cover_draws_both_files_at_size(tmp_path: Path) -> None:
    items = [
        cover.Life(date(2025, 1, 1), date(2025, 1, 2), True),
        cover.Life(date(2025, 2, 1), date(2026, 12, 1), False),
        cover.Life(date(2025, 3, 1), date(2027, 1, 5), True),  # past the last day: clipped
    ]
    first, last = date(2025, 1, 1), date(2026, 12, 1)
    img = cover.lifelines(items, first, (last - first).days, 3)
    assert img.shape == (3, (last - first).days + 1, 3)
    a = cover.draw(tmp_path / "k.png", items, first, last, False)
    b = cover.draw(tmp_path / "c.png", items, first, last, True, None, "Zz caption", "Zz source")
    assert release.png_size(a) == release.COVER_SIZE == release.png_size(b)
