"""가중 추정 지표 테스트."""

import pytest

from flipfact.eval.regulation_metrics import Stratum, weighted_accuracy


def test_all_correct_gives_one_for_point_and_less_for_lower_bound() -> None:
    strata = [Stratum("별표 1", 1000, 15, 15), Stratum("별표 2", 300, 15, 15)]

    result = weighted_accuracy(10, 10, strata)

    assert result.total == 1310
    assert result.point == 1.0
    assert 0.7 < result.conservative_lower < 0.9  # 15/15의 Wilson 하한은 약 0.796


def test_errors_in_disagreements_and_samples_lower_the_estimate() -> None:
    strata = [Stratum("A", 100, 10, 9)]

    result = weighted_accuracy(4, 3, strata)

    assert result.total == 104
    assert result.point == pytest.approx((3 + 100 * 0.9) / 104)


def test_pre_fix_accuracy_counts_known_errors_as_wrong() -> None:
    strata = [Stratum("A", 1068, 15, 15), Stratum("B", 237, 15, 15), Stratum("경계", 13, 5, 5)]

    before = weighted_accuracy(7, 5, strata)
    after = weighted_accuracy(7, 7, strata)

    assert before.point == pytest.approx(1323 / 1325)
    assert after.point == 1.0


@pytest.mark.parametrize(
    "disagreement, strata",
    [
        ((3, 4), [Stratum("A", 10, 5, 5)]),
        ((3, 2), [Stratum("A", 4, 5, 5)]),
        ((3, 2), [Stratum("A", 10, 5, 6)]),
        ((3, 2), [Stratum("A", 10, 0, 0)]),
    ],
)
def test_invalid_counts_are_rejected(disagreement: tuple[int, int], strata: list[Stratum]) -> None:
    with pytest.raises(ValueError):
        weighted_accuracy(disagreement[0], disagreement[1], strata)
