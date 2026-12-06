import pytest

from chattagcite.survival import removed_within


def test_removed_within_with_censoring() -> None:
    # four links: removed at 0.5 and 3 days; still there after 2 and 40 days
    rows = [(0.5, True), (2.0, False), (3.0, True), (40.0, False)]
    got = removed_within(rows, [1, 7, 30])
    assert got["links"] == 4 and got["removed"] == 2 and got["censored"] == 2
    # S(1) = 3/4; at 3 days 2 at risk, one removed: S(7) = 3/4 * 1/2 = 3/8
    assert got["removed_within_days"] == {"1": 0.25, "7": 0.625, "30": 0.625}


def test_ties_count_removals_first_and_negative_times_fail() -> None:
    got = removed_within([(1.0, False), (1.0, True)], [1])
    assert got["removed_within_days"]["1"] == 0.5
    assert removed_within([], [1])["removed_within_days"] == {"1": None}
    with pytest.raises(ValueError):
        removed_within([(-1.0, True)], [1])
