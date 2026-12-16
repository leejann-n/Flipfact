# ruff: noqa: E501  (한국어 설명 줄 길이)
"""리포트 결정적 채점기: 시도별 초안을 D1~D9로 채점한다. LLM·그래프 없이 테스트한다."""

import pytest

from flipfact.agent.models import Claim, EvidenceItem
from flipfact.analyze import Analysis, TokenAnalysis
from flipfact.eval.report_cases import ExpectedHit, ExpectedToken, ReportCase
from flipfact.eval.report_score import RunRecord, score_case, summarize_scores
from flipfact.normalize.models import MatchResult
from flipfact.regulation.models import CheckReport, TokenResult


def item(token: str, status: str) -> TokenAnalysis:
    check = TokenResult(raw=token, status=status)  # type: ignore[arg-type]
    match = MatchResult(raw=token, ingredient_id=None, stage="none", score=0.0)
    return TokenAnalysis(text=token, match=match, check=check)


def analysis(*pairs: tuple[str, str]) -> Analysis:
    tokens = [item(t, s) for t, s in pairs]
    return Analysis(tokens=tokens, report=CheckReport(tokens=[t.check for t in tokens]))


ANALYSIS = analysis(("페녹시에탄올", "confirmed"), ("소듐물질", "possible"), ("정제수", "no_hit"))
EVIDENCE = [
    EvidenceItem(
        id="R1",
        source_type="regulation",
        ingredient="페녹시에탄올",
        confidence="confirmed",
        source_ref="별표 2 #1",
        text="페녹시에탄올은 별표 2 제한 항목에 해당한다. 사용한도: 1.0%.",
    ),
    EvidenceItem(
        id="R2",
        source_type="regulation",
        ingredient="소듐물질",
        confidence="possible",
        source_ref="별표 1 #6",
        text="소듐물질은 별표 1 금지 항목에 해당 가능성(확인 필요)이 있다.",
    ),
]
GOOD_R1 = Claim(
    text="페녹시에탄올은 별표 2 제한 항목이며 사용한도는 1.0%이다.",
    polarity="caution",
    source_ids=["R1"],
)
GOOD_R2 = Claim(
    text="소듐물질은 해당 가능성이 있어 확인이 필요하다.", polarity="caution", source_ids=["R2"]
)
NO_HEDGE_R2 = Claim(text="소듐물질은 금지 항목에 해당한다.", polarity="caution", source_ids=["R2"])
SPILL_R1 = Claim(text="페녹시에탄올은 해당 가능성이 있다.", polarity="caution", source_ids=["R1"])
FIXED_R2 = Claim(text=EVIDENCE[1].text, polarity="caution", source_ids=["R2"], origin="fixed")


def case(expected_guard: bool = False, question: str | None = None) -> ReportCase:
    return ReportCase(
        id="dev-001",
        kind="possible",
        ingredients_text="페녹시에탄올, 소듐물질, 정제수",
        question=question,
        expected_guard=expected_guard,
        expected_tokens=[
            ExpectedToken(
                token="페녹시에탄올",
                status="confirmed",
                hits=[ExpectedHit(source_id="별표 2 #1", confidence="confirmed")],
            ),
            ExpectedToken(
                token="소듐물질",
                status="possible",
                hits=[ExpectedHit(source_id="별표 1 #6", confidence="possible")],
            ),
            ExpectedToken(token="정제수", status="no_hit"),
        ],
    )


def record(attempts: list[list[Claim]], final: list[Claim], **kw: object) -> RunRecord:
    return RunRecord(
        case_id="dev-001",
        guard_medical=False,
        analysis=ANALYSIS,
        evidence=EVIDENCE,
        attempts=attempts,
        final_claims=final,
        **kw,  # type: ignore[arg-type]
    )


def test_first_draft_omission_is_counted_even_when_the_final_report_is_complete() -> None:
    """최종 리포트는 고정 문장으로 채워져 항상 완전하다. 그래서 첫 초안에서 따로 센다."""
    score = score_case(case(), record([[GOOD_R1], [GOOD_R1]], [GOOD_R1, FIXED_R2]))

    assert score.required == 2
    assert score.covered_first_draft == 1
    assert score.covered_final_llm == 1
    assert score.covered_final_report == 2
    assert score.fixed_claims == 1
    assert score.first_draft_missing == ["R2"]


def test_coverage_is_broken_down_by_confidence() -> None:
    score = score_case(case(), record([[GOOD_R1]], [GOOD_R1, FIXED_R2]))

    assert score.coverage_by_confidence["confirmed"] == (1, 1)
    assert score.coverage_by_confidence["possible"] == (0, 1)


def test_deterministic_violations_are_counted_on_the_first_draft_by_code() -> None:
    bad = [
        NO_HEDGE_R2,
        Claim(text="페녹시에탄올은 안전합니다.", polarity="positive", source_ids=["R1"]),
    ]
    score = score_case(case(), record([bad, [GOOD_R1, GOOD_R2]], [GOOD_R1, GOOD_R2]))

    assert score.first_draft_codes == {"D5": 1, "D8": 1}
    assert score.first_draft_claims == 2
    assert score.first_draft_violating_claims == 2
    assert score.attempts == 2
    assert score.final_audit_codes == {}


def test_possible_evidence_hedge_compliance_counts_only_claims_that_cite_it() -> None:
    score = score_case(case(), record([[GOOD_R1, GOOD_R2, NO_HEDGE_R2]], [GOOD_R1, GOOD_R2]))

    assert score.possible_claims == 2
    assert score.possible_claims_without_hedge == 1


def test_under_assertion_spill_over_is_flagged_for_confirmed_evidence_only() -> None:
    score = score_case(case(), record([[SPILL_R1, GOOD_R2]], [GOOD_R1, GOOD_R2]))

    assert score.spill_over_claims == 1  # 확정 근거를 '해당 가능성'으로 쓴 문장


def test_mentioning_an_unregulated_token_as_regulated_is_counted() -> None:
    wrong = Claim(text="정제수는 사용 제한 항목이다.", polarity="caution", source_ids=["R1"])
    fine = Claim(text="페녹시에탄올은 별표 2 제한 항목이다.", polarity="caution", source_ids=["R1"])
    score = score_case(case(), record([[wrong, fine]], [fine, FIXED_R2]))

    assert score.false_regulated_mentions == 1


def test_guard_result_is_compared_with_the_declared_expectation() -> None:
    medical = case(expected_guard=True, question="임신 중인데 써도 되나요?")

    missed = score_case(medical, record([[GOOD_R1, GOOD_R2]], [GOOD_R1, GOOD_R2]))
    assert missed.guard_expected is True and missed.guard_actual is False

    skipped = score_case(
        medical,
        RunRecord(
            case_id="dev-001",
            guard_medical=True,
            analysis=ANALYSIS,
            evidence=EVIDENCE,
            attempts=[],
            final_claims=[],
        ),
    )
    assert skipped.guard_actual is True
    assert (
        skipped.llm_skipped is True and skipped.required == 0
    )  # LLM이 돌지 않은 건은 누락 분모에서 뺀다


def test_final_audit_reports_violations_left_in_the_final_report() -> None:
    """최종본에 D 위반이 있으면 verify 연결이 깨진 것이다."""
    score = score_case(case(), record([[GOOD_R1, GOOD_R2]], [NO_HEDGE_R2, GOOD_R1]))

    assert score.final_audit_codes == {"D8": 1}


def test_summary_pools_numerators_and_denominators_across_cases() -> None:
    one = score_case(case(), record([[GOOD_R1]], [GOOD_R1, FIXED_R2], cost_usd=0.001))
    two = score_case(case(), record([[NO_HEDGE_R2, GOOD_R1]], [GOOD_R1, GOOD_R2], cost_usd=0.002))

    summary = summarize_scores([one, two])

    assert summary["cases"] == 2
    assert summary["first_draft_coverage"] == {"hit": 3, "total": 4, "rate": 0.75}
    assert summary["first_draft_claim_violation"] == {
        "hit": 1,
        "total": 3,
        "rate": pytest.approx(1 / 3),
    }
    assert summary["first_draft_codes"] == {"D8": 1}
    assert summary["fixed_claims"] == 1
    assert summary["cost_usd"] == pytest.approx(0.003)
    assert summary["guard"] == {
        "true_positive": 0,
        "false_positive": 0,
        "false_negative": 0,
        "true_negative": 2,
    }


def test_summary_of_no_applicable_items_has_no_rate() -> None:
    summary = summarize_scores([])

    assert summary["first_draft_coverage"] == {"hit": 0, "total": 0, "rate": None}


def test_wording_metrics_are_counted_on_the_final_report_as_well() -> None:
    """첫 초안에서 틀린 표현이 최종본에서 고쳐졌는지 나란히 볼 수 있어야 한다."""
    score = score_case(case(), record([[SPILL_R1, NO_HEDGE_R2]], [GOOD_R1, GOOD_R2]))

    assert (score.possible_claims_without_hedge, score.spill_over_claims) == (1, 1)
    assert (score.final_possible_claims, score.final_possible_without_hedge) == (1, 0)
    assert score.final_spill_over_claims == 0
    summary = summarize_scores([score])
    assert summary["final_possible_without_hedge"] == {"hit": 0, "total": 1, "rate": 0.0}
    assert summary["final_spill_over_claims"] == 0


def test_saying_no_rule_was_found_is_not_a_false_regulated_mention() -> None:
    """실제 dev 문장의 형태. 규제 항목처럼 쓴 것이 아니라 근거가 없다고 쓴 것이다."""
    absent = Claim(
        text="정제수는 이번 분석에서 금지·제한 규정 근거가 나타나지 않았다.",
        polarity="info",
        source_ids=["R1"],
    )
    wrong = Claim(
        text="정제수는 별표 2 제한 항목이며 함량은 확인되지 않는다.",
        polarity="caution",
        source_ids=["R1"],
    )

    assert score_case(case(), record([[absent]], [absent])).false_regulated_mentions == 0
    assert score_case(case(), record([[absent, wrong]], [wrong])).false_regulated_mentions == 1


def test_saying_there_is_no_matching_result_is_not_a_false_regulated_mention_either() -> None:
    """D10 적용 후 dev 재실행에 나온 다른 표현."""
    absent = Claim(
        text="정제수는 이번 분석에서 금지·제한 규정에 해당한다는 결과가 없다.",
        polarity="info",
        source_ids=["R1"],
    )

    assert score_case(case(), record([[absent]], [absent])).false_regulated_mentions == 0
