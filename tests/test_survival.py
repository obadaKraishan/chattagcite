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


def test_type_shares_within() -> None:
    from chattagcite.survival import type_shares_within

    rows = [
        (0.2, "tag_stripped"),
        (0.5, "revert"),
        (3.0, "tag_stripped"),
        (20.0, "citation_removed"),
    ]
    got = type_shares_within(rows, [1, 7, 30], "tag_stripped")
    assert got["1"] == {"removed": 2, "tag_stripped": 1, "share": 0.5}
    assert got["7"]["share"] == 2 / 3 and got["30"]["removed"] == 4  # unrounded
    assert type_shares_within([], [1], "tag_stripped")["1"]["share"] is None


def test_shares_are_unrounded_so_a_percent_is_rounded_once() -> None:
    # 21 of 41 at risk removed within a day: the share is 21/41 exactly, not 0.5122
    rows = [(0.5, True)] * 21 + [(2.0, False)] * 20
    assert removed_within(rows, [1])["removed_within_days"]["1"] == 21 / 41
