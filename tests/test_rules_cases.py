"""rules 평가셋 (a) 추출 테스트."""

from pathlib import Path

import pytest

from flipfact.eval.rules_cases import load_annex_cases, sample_annex_cases, write_annex_cases
from flipfact.regulation.index import RuleRecord


def rules_pool(count_per_annex: int = 60) -> list[RuleRecord]:
    return [
        RuleRecord(
            id=f"a{annex}-x-{n:04d}",
            source_id=f"고시 별표 {annex} #{n}",
            law_name="규정",
            notice_no="고시",
            effective_date="2026-03-18",
            annex=annex,
            category="" if annex == 1 else "기타",
            seq=n,
            name=f"성분{annex}-{n}",
            cas=[f"1-1-{n}"],
        )
        for annex in (1, 2)
        for n in range(count_per_annex)
    ]


def test_sample_has_forty_per_annex_split_six_to_four() -> None:
    cases = sample_annex_cases(rules_pool())

    assert len(cases) == 80
    for annex in (1, 2):
        picked = [c for c in cases if c.annex == annex]
        assert len(picked) == 40
        assert sum(c.split == "dev" for c in picked) == 24
        assert sum(c.split == "test" for c in picked) == 16


def test_same_seed_gives_same_sample_and_other_seed_differs() -> None:
    pool = rules_pool()

    assert sample_annex_cases(pool, seed=1) == sample_annex_cases(pool, seed=1)
    assert sample_annex_cases(pool, seed=1) != sample_annex_cases(pool, seed=2)


def test_one_annex_pool_change_does_not_move_the_other_annex_sample() -> None:
    pool = rules_pool()
    smaller = [r for r in pool if not (r.annex == 2 and r.seq == 5)]

    first = {c.case_id for c in sample_annex_cases(pool) if c.annex == 1}
    second = {c.case_id for c in sample_annex_cases(smaller) if c.annex == 1}

    assert first == second


def test_no_case_is_in_both_splits() -> None:
    cases = sample_annex_cases(rules_pool())

    ids = [c.rule_id for c in cases]
    assert len(ids) == len(set(ids))


def test_too_small_pool_is_rejected() -> None:
    with pytest.raises(ValueError, match="적다"):
        sample_annex_cases(rules_pool(10))


def test_write_and_load_round_trip_per_split(tmp_path: Path) -> None:
    cases = sample_annex_cases(rules_pool())
    write_annex_cases(cases, tmp_path)

    dev = load_annex_cases("dev", tmp_path)
    test = load_annex_cases("test", tmp_path)

    assert {c.case_id for c in dev} | {c.case_id for c in test} == {c.case_id for c in cases}
    assert {c.case_id for c in dev}.isdisjoint({c.case_id for c in test})
    assert all(c.split == "dev" for c in dev)


def test_loader_rejects_mixed_splits(tmp_path: Path) -> None:
    cases = sample_annex_cases(rules_pool())
    write_annex_cases(cases, tmp_path)
    dev_file = tmp_path / "dev" / "rules_annex_cases.jsonl"
    test_file = tmp_path / "test" / "rules_annex_cases.jsonl"
    dev_file.write_text(test_file.read_text(encoding="utf-8"), encoding="utf-8")

    with pytest.raises(ValueError, match="다른 분할"):
        load_annex_cases("dev", tmp_path)
