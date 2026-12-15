"""별표 파싱 표본 추출 테스트."""

import pytest

from flipfact.config import REGULATION_PARSE_SEED
from flipfact.eval.regulation_sample import allocate_proportionally, draw_regulation_parse_sample

ANNEX2_SIZES = {"보존제": 59, "자외선 차단": 32, "염모제": 75, "기타": 82}


def ids(prefix: str, n: int) -> list[str]:
    return [f"{prefix}-{i:04d}" for i in range(1, n + 1)]


def test_allocation_matches_real_annex2_counts() -> None:
    allocation = allocate_proportionally(ANNEX2_SIZES, 50)

    assert allocation == {"보존제": 12, "자외선 차단": 6, "염모제": 15, "기타": 17}
    assert sum(allocation.values()) == 50


def test_allocation_always_sums_to_total() -> None:
    for total in range(1, 24):  # 모집단 23
        assert sum(allocate_proportionally({"a": 7, "b": 13, "c": 3}, total).values()) == total


def test_allocation_tie_goes_to_earlier_category() -> None:
    assert allocate_proportionally({"a": 1, "b": 1}, 1) == {"a": 1, "b": 0}


def test_allocation_rejects_oversized_sample() -> None:
    with pytest.raises(ValueError):
        allocate_proportionally({"a": 2}, 3)


def draw(seed: int) -> dict[str, list[str]]:
    by_category = {c: ids(c, n) for c, n in ANNEX2_SIZES.items()}
    return draw_regulation_parse_sample(
        ids("a1", 1077), by_category, seed=seed, annex1_size=50, annex2_size=50
    )


def test_sample_sizes_per_stratum() -> None:
    sample = draw(REGULATION_PARSE_SEED)

    assert len(sample["별표 1"]) == 50
    assert {k: len(v) for k, v in sample.items() if k != "별표 1"} == {
        "별표 2 보존제": 12,
        "별표 2 자외선 차단": 6,
        "별표 2 염모제": 15,
        "별표 2 기타": 17,
    }
    flat = [i for v in sample.values() for i in v]
    assert len(flat) == len(set(flat)) == 100


def test_same_seed_same_sample_and_other_seed_differs() -> None:
    assert draw(REGULATION_PARSE_SEED) == draw(REGULATION_PARSE_SEED)
    assert draw(REGULATION_PARSE_SEED) != draw(REGULATION_PARSE_SEED + 1)


def test_sample_does_not_depend_on_input_order() -> None:
    by_category = {c: list(reversed(ids(c, n))) for c, n in ANNEX2_SIZES.items()}

    shuffled = draw_regulation_parse_sample(
        list(reversed(ids("a1", 1077))),
        by_category,
        seed=REGULATION_PARSE_SEED,
        annex1_size=50,
        annex2_size=50,
    )

    assert shuffled == draw(REGULATION_PARSE_SEED)


def test_ids_within_a_stratum_are_sorted() -> None:
    for chosen in draw(REGULATION_PARSE_SEED).values():
        assert chosen == sorted(chosen)
