# ruff: noqa: E501  (한국어 설명 줄 길이)
"""일치도 통계 테스트: 손으로 계산한 값, 부트스트랩 재현성, ADR-023 중단 규칙."""

import pytest

from flipfact.eval.agreement import (
    Interval,
    bootstrap_interval,
    cluster_bootstrap_interval,
    cohen_kappa,
    decide_judge_status,
    gwet_ac1,
    percent_agreement,
)

# 두 채점자의 2x2 표: (예,예) 20, (예,아니오) 5, (아니오,예) 10, (아니오,아니오) 15 → n=50
A = [True] * 25 + [False] * 25
B = [True] * 20 + [False] * 5 + [True] * 10 + [False] * 15


def test_percent_agreement_counts_matching_pairs() -> None:
    assert percent_agreement(A, B) == pytest.approx(0.7)


def test_cohen_kappa_matches_hand_calculation() -> None:
    # po=0.7, pe = 0.5*0.6 + 0.5*0.4 = 0.5 → kappa = 0.4
    assert cohen_kappa(A, B) == pytest.approx(0.4)


def test_gwet_ac1_matches_hand_calculation() -> None:
    # pi=(0.5+0.6)/2=0.55, pe=2*0.55*0.45=0.495 → (0.7-0.495)/(1-0.495)
    assert gwet_ac1(A, B) == pytest.approx((0.7 - 0.495) / 0.505)


def test_perfect_agreement_gives_one() -> None:
    labels = [True, False, True, True, False]
    assert cohen_kappa(labels, labels) == pytest.approx(1.0)


def test_kappa_is_undefined_when_both_raters_use_one_label() -> None:
    assert cohen_kappa([True] * 5, [True] * 5) is None


def test_ac1_stays_defined_when_one_label_dominates() -> None:
    """정답이 한쪽에 쏠리면 kappa는 낮아지거나 정의되지 않지만 AC1은 일치율에 가깝게 나온다."""
    judge = [True] * 19 + [False]
    human = [True] * 20
    assert cohen_kappa(judge, human) == pytest.approx(0.0)
    assert gwet_ac1(judge, human) == pytest.approx(0.95, abs=0.01)


def test_mismatched_lengths_and_empty_input_are_rejected() -> None:
    with pytest.raises(ValueError):
        cohen_kappa([True], [True, False])
    with pytest.raises(ValueError):
        percent_agreement([], [])


def test_bootstrap_interval_is_reproducible_with_a_seed() -> None:
    first = bootstrap_interval(A, B, cohen_kappa, resamples=2000, seed=1)
    again = bootstrap_interval(A, B, cohen_kappa, resamples=2000, seed=1)
    other = bootstrap_interval(A, B, cohen_kappa, resamples=2000, seed=2)

    assert first == again
    assert (first.low, first.high) != (other.low, other.high)


def test_bootstrap_interval_covers_the_point_estimate_and_is_wide_for_n_50() -> None:
    interval = bootstrap_interval(A, B, cohen_kappa, resamples=5000, seed=7)

    assert interval.low < 0.4 < interval.high
    assert 0.25 < interval.high - interval.low < 0.7  # n=50, kappa 0.4 → 반폭 0.2~0.3 안팎
    assert interval.undefined == 0


def test_bootstrap_counts_resamples_where_kappa_is_undefined() -> None:
    """표본이 작고 한쪽 라벨뿐인 재표본에서는 kappa를 계산할 수 없다. 버리되 건수를 돌려준다."""
    judge = [True, True, True, False]
    human = [True, True, True, False]
    interval = bootstrap_interval(judge, human, cohen_kappa, resamples=2000, seed=3)

    assert interval.undefined > 0
    assert interval.low == pytest.approx(1.0) and interval.high == pytest.approx(1.0)


def test_cluster_bootstrap_resamples_whole_clusters() -> None:
    """같은 케이스의 문장은 함께 뽑힌다. 케이스가 하나뿐이면 모든 재표본이 같아 구간이 한 점이다."""
    judge = [True, False, True, False]
    human = [True, False, False, True]
    one_case = cluster_bootstrap_interval(
        judge, human, ["c1"] * 4, cohen_kappa, resamples=500, seed=1
    )
    assert one_case.low == pytest.approx(one_case.high) == pytest.approx(cohen_kappa(judge, human))


def test_cluster_bootstrap_is_wider_when_errors_are_clustered() -> None:
    judge = [True] * 20 + [False] * 20
    human = [True] * 20 + [False] * 10 + [True] * 10  # 틀린 10개가 한 케이스에 몰려 있다
    clusters = [f"c{i // 4}" for i in range(30)] + ["c-bad"] * 10
    pair = bootstrap_interval(judge, human, cohen_kappa, resamples=3000, seed=5)
    grouped = cluster_bootstrap_interval(
        judge, human, clusters, cohen_kappa, resamples=3000, seed=5
    )

    assert grouped.high - grouped.low > pair.high - pair.low


# --- ADR-023 중단 규칙과 표기 기준 -------------------------------------------------------


def interval(low: float, high: float) -> Interval:
    return Interval(low=low, high=high, undefined=0)


def test_stage_one_stops_as_indicator_when_the_criterion_is_met() -> None:
    assert decide_judge_status(0.7, interval(0.45, 0.9), stage=1) == "indicator"
    assert decide_judge_status(0.6, interval(0.4, 0.85), stage=1) == "indicator"  # 경계는 충족


def test_stage_one_stops_as_reference_when_the_upper_bound_is_below_point_six() -> None:
    assert decide_judge_status(0.3, interval(0.05, 0.55), stage=1) == "reference"
    assert (
        decide_judge_status(0.4, interval(0.1, 0.6), stage=1) == "extend"
    )  # 상한 = 0.6은 '미만'이 아니다


def test_stage_one_extends_when_ambiguous() -> None:
    assert decide_judge_status(0.65, interval(0.35, 0.9), stage=1) == "extend"  # 하한 미달
    assert (
        decide_judge_status(0.55, interval(0.3, 0.8), stage=1) == "extend"
    )  # 점추정 미달, 상한은 넘음


def test_stage_one_extends_when_kappa_is_undefined() -> None:
    assert decide_judge_status(None, interval(0.0, 0.0), stage=1) == "extend"


def test_stage_two_is_final_and_never_extends() -> None:
    assert decide_judge_status(0.7, interval(0.45, 0.9), stage=2) == "indicator"
    assert decide_judge_status(0.65, interval(0.35, 0.9), stage=2) == "reference"
    assert decide_judge_status(None, interval(0.0, 0.0), stage=2) == "reference"


def test_unknown_stage_is_rejected() -> None:
    with pytest.raises(ValueError):
        decide_judge_status(0.7, interval(0.5, 0.9), stage=3)
