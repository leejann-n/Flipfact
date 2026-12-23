"""커밋된 데모 예시가 규칙을 지키는지 점검한다 (파일만 읽고 API는 부르지 않는다).

예시는 한 번 만들어 커밋하는 결과물이라, 데이터나 스펙이 바뀌었는데 예시가 그대로면 어긋난다.
여기서 그 어긋남을 잡는다. 어긋나면 `scripts/make_demo_examples.py --run`으로 다시 만든다.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

import pytest

from flipfact import config
from flipfact.agent.prompts import PROMPT_DIR
from flipfact.demo.examples import load_examples, load_specs
from flipfact.demo.integrity import content_matches
from flipfact.demo.models import DemoExample
from flipfact.release.public_check import PublicCheckError, _squash, brand_fingerprints
from flipfact.service.analysis import ALLERGY_SCOPE_NOTE

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = load_examples(ROOT / config.DEMO_DIR / "examples")
SPECS = load_specs(ROOT / config.DEMO_DIR / "specs.json")
BY_ID = {e.id: e for e in EXAMPLES}
MANIFEST = ROOT / "data/manifests/raw_manifest.csv"


def latest_snapshot() -> str:
    """커밋된 수집 기록(원본 해시 목록)에서 가장 최근 수집일."""
    with MANIFEST.open(encoding="utf-8", newline="") as handle:
        dates = [row["snapshot_date"] for row in csv.DictReader(handle) if row["snapshot_date"]]
    return max(dates)


def test_there_is_one_example_per_spec_in_the_same_order() -> None:
    assert [e.id for e in EXAMPLES] == [s.id for s in SPECS]


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda e: e.id)
def test_the_example_was_made_from_the_current_spec(example: DemoExample) -> None:
    spec = next(s for s in SPECS if s.id == example.id)

    assert example.request.text == spec.text
    assert example.request.profile == spec.profile
    assert example.request.question == spec.question
    assert example.focus == spec.focus and example.title == spec.title


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda e: e.id)
def test_the_example_is_made_on_the_current_data_snapshot(example: DemoExample) -> None:
    """데이터를 새로 받았는데 예시를 다시 만들지 않았다면 여기서 실패한다."""
    assert example.generation.data_snapshot == latest_snapshot(), (
        "예시의 데이터 기준일이 현재 수집 기록과 다르다. make_demo_examples.py --run으로 재생성."
    )


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda e: e.id)
def test_the_generation_conditions_are_complete(example: DemoExample) -> None:
    info = example.generation

    assert info.model and info.judge_model and info.notice_no and info.effective_date
    assert re.fullmatch(r"[0-9a-f]{7,40}", info.commit_sha)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", info.generated_on)
    assert (PROMPT_DIR / f"{info.draft_prompt}.md").is_file()
    assert (PROMPT_DIR / f"{info.verify_prompt}.md").is_file()
    assert info.model in config.LLM_MODELS_WITHOUT_CONFIRMATION  # 비용 보호: 기본 모델로만 만든다
    assert 0 < info.cost_usd <= config.DEMO_MAX_COST_USD and info.llm_calls >= 2


def test_the_whole_set_stays_within_the_approved_cost_cap() -> None:
    assert sum(e.generation.cost_usd for e in EXAMPLES) <= config.DEMO_MAX_COST_USD


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda e: e.id)
def test_every_example_is_labeled_fictional_and_every_claim_is_cited(example: DemoExample) -> None:
    evidence_ids = {e.id for e in example.report.evidence}

    assert example.label == "예시용 가상 목록"
    assert example.report.claims
    for claim in example.report.claims:
        assert claim.source_ids and set(claim.source_ids) <= evidence_ids  # 근거 없는 주장 없음


def statuses(example: DemoExample) -> dict[str, str]:
    return {t.text: t.check.status for t in example.report.analysis.tokens}


def test_basic_example_shows_limits_conditional_and_footnotes() -> None:
    example = BY_ID["basic"]
    tokens = {t.text: t for t in example.report.analysis.tokens}

    restricted = [t for t in tokens.values() if t.check.status == "confirmed"]
    assert restricted and all(
        v.type == "restricted" and v.limit_raw for t in restricted for v in t.check.violations
    )
    assert "conditional" in statuses(example).values()
    assert any(c.source_ids and "R" in c.source_ids[0] for c in example.report.claims)


def test_transparency_example_shows_unchecked_out_of_scope_and_no_evidence() -> None:
    example = BY_ID["transparency"]
    tokens = example.report.analysis.tokens

    unchecked = [t for t in tokens if t.check.status == "unchecked"]
    assert unchecked and all(t.check.candidates for t in unchecked)  # 후보 이름이 함께 나온다
    assert "out_of_scope" in statuses(example).values()
    assert any(t.no_knowledge for t in tokens)  # 공식 근거 없음


def test_profile_example_shows_pregnancy_notice_and_allergy_matches_by_name() -> None:
    notes = BY_ID["profile"].report.profile_notes

    assert any("임신·수유" in n and n.endswith("상의하세요.") for n in notes)
    assert ALLERGY_SCOPE_NOTE in notes
    assert "내가 표시한 '리날룰'이(가) 성분표에 있습니다." in notes  # 글자가 같다
    assert (
        "내가 표시한 'Citronellol'은(는) 성분표의 '시트로넬올'와(과) 같은 성분입니다." in notes
    )  # 영문명으로 적어도 같은 성분을 찾는다
    assert any("'땅콩오일'" in n and "확인되지 않았습니다" in n for n in notes)  # 없다고 말한다


def test_examples_do_not_overlap_with_brand_product_originals() -> None:
    """브랜드 원문(로컬 전용)이 있을 때만 점검한다. 연속 3개 성분이 같은 제품이 있으면 실패."""
    raw = ROOT / "data/raw/products/ingredients_raw.txt"
    try:
        prints = brand_fingerprints(raw, k=3)
    except PublicCheckError:
        pytest.skip("브랜드 원문이 이 환경에 없다")
    for example in EXAMPLES:
        tokens = [t for t in (_squash(x) for x in re.split(r"\s*,\s*", example.request.text)) if t]
        grams = ("".join(tokens[i : i + 3]) for i in range(len(tokens) - 2))
        assert not any(g in prints for g in grams), example.id


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda e: e.id)
def test_the_committed_content_matches_its_stored_hash(example: DemoExample) -> None:
    """리포트나 입력을 손으로 고치면 여기서 실패한다. 고쳤다면 다시 생성해야 한다."""
    assert content_matches(example), "예시의 입력·리포트가 저장된 해시와 다르다(손으로 수정했나?)."


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda e: e.id)
def test_the_hash_basis_is_stated(example: DemoExample) -> None:
    basis = example.generation.hash_basis

    assert basis == "generated" or re.fullmatch(r"backfilled \d{4}-\d{2}-\d{2}", basis)
