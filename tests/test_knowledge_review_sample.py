"""K5 표본 추출과 기록 테스트."""

import csv
from datetime import date
from pathlib import Path

import pytest

from flipfact.rag.knowledge import Claim, KnowledgeClaim, KnowledgeDoc
from flipfact.rag.review_sample import (
    record_result,
    sample_claims,
    write_review_sheet,
)


def make_docs(count: int) -> list[KnowledgeDoc]:
    claim = Claim(
        text="문장",
        source_url="https://example.go.kr",
        source_title="t",
        accessed=date(2026, 12, 15),
        evidence_locator="x",
    )
    items = tuple(
        KnowledgeClaim(
            claim_id=f"i/regulation/{n}", ingredient_id="i", section="regulation", claim=claim
        )
        for n in range(count)
    )
    return [KnowledgeDoc(ingredient_id="i", name_ko="n", file="i.yaml", claims=items)]


def test_sample_is_seeded_and_independent_of_input_order() -> None:
    docs = make_docs(60)
    first = [c.claim_id for c in sample_claims(docs, size=10, seed=1)]
    again = [c.claim_id for c in sample_claims(docs, size=10, seed=1)]
    other = [c.claim_id for c in sample_claims(docs, size=10, seed=2)]

    assert first == again
    assert first != other
    assert len(set(first)) == 10


def test_sample_is_whole_set_when_fewer_claims_than_size() -> None:
    assert len(sample_claims(make_docs(5), size=30)) == 5


def test_sheet_starts_empty_and_only_recorded_answers_are_filled(tmp_path: Path) -> None:
    sample = sample_claims(make_docs(10), size=3, seed=1)
    path = tmp_path / "review.csv"
    write_review_sheet(path, sample)

    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert [r["result"] for r in rows] == ["", "", ""]

    record_result(path, rows[1]["claim_id"], "error", "한도가 다름")
    after = list(csv.DictReader(path.open(encoding="utf-8")))
    assert [r["result"] for r in after] == ["", "error", ""]
    assert after[1]["note"] == "한도가 다름"


def test_record_rejects_unknown_claim_and_bad_result(tmp_path: Path) -> None:
    path = tmp_path / "review.csv"
    write_review_sheet(path, sample_claims(make_docs(3), size=2, seed=1))

    with pytest.raises(ValueError, match="시트에 없는"):
        record_result(path, "없는/claim/0", "ok", "")
    with pytest.raises(ValueError, match="result는"):
        record_result(path, "i/regulation/0", "good", "")
