"""커밋된 알레르기 평가셋이 ADR-044가 고정한 조건을 지키는지 확인한다."""

import csv
from pathlib import Path

import pytest

from flipfact.config import DB_PATH, SERVICE_MAX_ALLERGY_CHARS
from flipfact.eval.allergy_cases import (
    DECISIONS_PATH,
    MIN_QUOTAS,
    check_quotas,
    read_cases,
)
from flipfact.eval.allergy_master import AllergyMaster
from flipfact.eval.allergy_split import SPLIT_PATH, read_split

SPLITS = ("dev", "test")


def cases_of(split: str):
    return read_cases(Path(f"data/eval/{split}/allergy_cases.jsonl"))


@pytest.mark.parametrize("split", SPLITS)
def test_committed_cases_meet_the_adr_minimums(split: str) -> None:
    report = check_quotas(cases_of(split), MIN_QUOTAS[split])
    assert report.shortfalls == []


@pytest.mark.parametrize("split", SPLITS)
def test_inputs_belong_to_their_own_split_only(split: str) -> None:
    spl = read_split(SPLIT_PATH)
    own, other = (spl.dev, spl.test) if split == "dev" else (spl.test, spl.dev)
    for case in cases_of(split):
        assert case.input_id in own
        assert case.input_id not in other
        assert case.split == split


@pytest.mark.parametrize("split", SPLITS)
def test_excluded_and_human_reviewed_records_never_appear(split: str) -> None:
    spl = read_split(SPLIT_PATH)
    banned = set(spl.excluded)
    with DECISIONS_PATH.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            banned.update(row["ingredient_ids"].split("|"))
    for case in cases_of(split):
        assert case.input_id not in banned
        assert not {t.ingredient_id for t in case.tokens} & banned


@pytest.mark.parametrize("split", SPLITS)
def test_case_fields_are_consistent(split: str) -> None:
    cases = cases_of(split)
    assert len({c.id for c in cases}) == len(cases)
    for case in cases:
        assert len(case.input) <= SERVICE_MAX_ALLERGY_CHARS
        if case.variant_type in {"typo", "spacing"}:
            assert case.variant_source == "script"
        if case.variant_type in {"old_name", "english_alias"}:
            assert case.variant_source == "handwritten"
        assert (case.neighbor_id is not None) <= (not case.expected_present)


@pytest.mark.skipif(not DB_PATH.exists(), reason="로컬 마스터 DB가 없다")
@pytest.mark.parametrize("split", SPLITS)
def test_labels_follow_master_record_identity(split: str) -> None:
    master = AllergyMaster(DB_PATH)
    for case in cases_of(split):
        present = any(master.same_ingredient(case.input_id, t.ingredient_id) for t in case.tokens)
        assert present == case.expected_present, case.id
        if case.neighbor_id:
            assert not master.same_ingredient(case.input_id, case.neighbor_id)
