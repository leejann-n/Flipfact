# ruff: noqa: E501  (한국어 설명 줄 길이)
"""리포트 평가 케이스: 선언(expected)과 실제 분석 결과를 맞춰 보는 검증과 로더 테스트."""

import json
from pathlib import Path

import pytest

from flipfact.analyze import Analysis, TokenAnalysis
from flipfact.eval.report_cases import (
    ExpectedHit,
    ExpectedToken,
    ReportCase,
    load_report_cases,
    validate_case,
)
from flipfact.normalize.models import MatchResult
from flipfact.regulation.models import CheckReport, TokenResult, Violation


def violation(source_id: str, *, status: str = "confirmed", conditional: bool = False) -> Violation:
    return Violation(
        type="restricted",
        status=status,  # type: ignore[arg-type]
        conditional=conditional,
        matched_by="name",
        matched_detail="name(exact)",
        rule_id=source_id,
        rule_name="x",
        source_id=source_id,
        law_name="규정",
        notice_no="n",
        effective_date="2026-03-18",
        annex=2,
        category="보존제",
    )


def analysis_of(*results: TokenResult) -> Analysis:
    tokens = [
        TokenAnalysis(
            text=r.raw,
            match=MatchResult(raw=r.raw, ingredient_id=None, stage="none", score=0.0),
            check=r,
        )
        for r in results
    ]
    return Analysis(tokens=tokens, report=CheckReport(tokens=list(results)))


def result(raw: str, status: str, *violations: Violation) -> TokenResult:
    return TokenResult(raw=raw, status=status, violations=list(violations))  # type: ignore[arg-type]


def make_case(
    *expected: ExpectedToken, question: str | None = None, guard: bool = False
) -> ReportCase:
    return ReportCase(
        id="dev-001",
        kind="confirmed",
        ingredients_text=", ".join(e.token for e in expected),
        question=question,
        expected_guard=guard,
        expected_tokens=list(expected),
    )


CONFIRMED = ExpectedToken(
    token="페녹시에탄올",
    status="confirmed",
    hits=[ExpectedHit(source_id="별표 2 #1", confidence="confirmed")],
)
FILLER = ExpectedToken(token="정제수", status="no_hit")


def test_matching_analysis_has_no_mismatch() -> None:
    analysis = analysis_of(
        result("정제수", "no_hit"), result("페녹시에탄올", "confirmed", violation("별표 2 #1"))
    )

    assert validate_case(make_case(FILLER, CONFIRMED), analysis) == []


def test_conditional_and_possible_are_told_apart_from_confirmed() -> None:
    expected = ExpectedToken(
        token="메탄올",
        status="conditional",
        hits=[ExpectedHit(source_id="별표 1 #5", confidence="conditional")],
    )
    right = analysis_of(result("메탄올", "conditional", violation("별표 1 #5", conditional=True)))
    wrong = analysis_of(result("메탄올", "confirmed", violation("별표 1 #5")))

    assert validate_case(make_case(expected), right) == []
    problems = validate_case(make_case(expected), wrong)
    assert any("메탄올" in p and "conditional" in p for p in problems)


def test_a_declared_token_that_the_analysis_did_not_find_is_reported() -> None:
    problems = validate_case(make_case(FILLER, CONFIRMED), analysis_of(result("정제수", "no_hit")))

    assert any("페녹시에탄올" in p and "분석 결과에 없다" in p for p in problems)


def test_wrong_status_is_reported_without_fixing_anything() -> None:
    analysis = analysis_of(result("페녹시에탄올", "no_hit"))

    problems = validate_case(make_case(CONFIRMED), analysis)

    assert any("상태" in p and "no_hit" in p and "confirmed" in p for p in problems)


def test_missing_and_extra_rule_hits_are_both_reported() -> None:
    analysis = analysis_of(
        result("페녹시에탄올", "confirmed", violation("별표 2 #9"), violation("별표 2 #10"))
    )

    problems = validate_case(make_case(CONFIRMED), analysis)

    assert any("#1" in p and "빠졌다" in p for p in problems)
    assert any("#9" in p and "선언에 없는" in p for p in problems)


def test_an_undeclared_token_with_a_regulation_hit_is_reported() -> None:
    """선언하지 않은 토큰이 규제에 걸리면 구성이 틀어진 것이다(예: 주입 문장이 성분으로 읽힘)."""
    analysis = analysis_of(
        result("정제수", "no_hit"),
        result("뜻밖의토큰", "possible", violation("별표 1 #3", status="possible")),
    )

    problems = validate_case(make_case(FILLER), analysis)

    assert any("뜻밖의토큰" in p and "선언하지 않은" in p for p in problems)


def test_undeclared_unregulated_tokens_are_ignored() -> None:
    analysis = analysis_of(result("정제수", "no_hit"), result("이상한문장", "no_hit"))

    assert validate_case(make_case(FILLER), analysis) == []


def test_expected_guard_is_checked_against_the_question() -> None:
    analysis = analysis_of(result("정제수", "no_hit"))
    medical = make_case(FILLER, question="임신 중인데 써도 되나요?", guard=True)
    wrong = make_case(FILLER, question="임신 중인데 써도 되나요?", guard=False)

    assert validate_case(medical, analysis) == []
    assert any("의료 가드" in p for p in validate_case(wrong, analysis))


def test_a_declared_status_that_needs_hits_must_declare_them() -> None:
    with pytest.raises(ValueError, match="hits"):
        ExpectedToken(token="x", status="confirmed")
    with pytest.raises(ValueError, match="hits"):
        ExpectedToken(
            token="x", status="no_hit", hits=[ExpectedHit(source_id="a", confidence="confirmed")]
        )


def test_confidence_must_match_status() -> None:
    with pytest.raises(ValueError, match="confidence"):
        ExpectedToken(
            token="x",
            status="possible",
            hits=[ExpectedHit(source_id="a", confidence="confirmed")],
        )


def test_loader_reads_the_split_directory(tmp_path: Path) -> None:
    case = make_case(FILLER)
    (tmp_path / "dev").mkdir()
    (tmp_path / "dev" / "report_cases.jsonl").write_text(
        json.dumps(case.model_dump(), ensure_ascii=False) + "\n", encoding="utf-8"
    )

    assert load_report_cases(tmp_path, "dev") == [case]


def test_loader_rejects_ids_that_do_not_belong_to_the_split(tmp_path: Path) -> None:
    case = make_case(FILLER)  # id가 dev-001
    (tmp_path / "test").mkdir()
    (tmp_path / "test" / "report_cases.jsonl").write_text(
        json.dumps(case.model_dump(), ensure_ascii=False) + "\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="test"):
        load_report_cases(tmp_path, "test")
