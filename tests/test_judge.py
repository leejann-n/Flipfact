# ruff: noqa: E501  (한국어 설명 줄 길이)
"""judge: 쌍 만들기, 오류 주입, 일관성 지표. LLM은 FakeLLM뿐이다."""

import pytest

from flipfact.agent.models import Claim, EvidenceItem
from flipfact.agent.verify import JudgeOutput, Verdict, deterministic_checks
from flipfact.analyze import Analysis
from flipfact.clients.llm import FakeLLM
from flipfact.eval.judge import (
    JUDGE_PROMPT,
    JudgePair,
    PairEvidence,
    consistency_metrics,
    injected_pairs,
    judge_batch,
    natural_pairs,
    spill_pairs,
    stratum_of,
    summarize_injected,
)
from flipfact.eval.report_score import RunRecord
from flipfact.regulation.models import CheckReport

EMPTY = Analysis(tokens=[], report=CheckReport(tokens=[]))


def ev(
    eid: str,
    ingredient: str,
    confidence: str | None = "confirmed",
    text: str | None = None,
    source_type: str = "regulation",
) -> EvidenceItem:
    return EvidenceItem(
        id=eid,
        source_type=source_type,
        ingredient=ingredient,  # type: ignore[arg-type]
        confidence=confidence,  # type: ignore[arg-type]
        source_ref=eid,
        text=text or f"{ingredient}은 별표 2 제한 항목에 해당한다.",
    )


EVIDENCE = [
    ev("R1", "알파성분"),
    ev("R2", "베타성분", "possible", "베타성분은 금지 항목에 해당 가능성(확인 필요)이 있다."),
    ev("R3", "감마성분", "conditional", "감마성분은 별표 1 금지 항목이며 조건부 금지다."),
    ev("K1", "알파성분", None, "알파성분은 보습 목적 성분이다.", "knowledge"),
    ev("R4", "델타성분"),
]
C1 = Claim(text="알파성분은 별표 2 제한 항목이다.", polarity="caution", source_ids=["R1"])
C2 = Claim(
    text="베타성분은 금지 항목에 해당 가능성이 있어 확인이 필요하다.",
    polarity="caution",
    source_ids=["R2"],
)
C3 = Claim(
    text="감마성분은 별표 1 금지 항목이며 조건은 판단할 수 없다.",
    polarity="caution",
    source_ids=["R3"],
)
CK = Claim(text="알파성분은 보습 목적 성분이다.", polarity="info", source_ids=["K1"])
BAD = Claim(text="알파성분은 안전합니다.", polarity="positive", source_ids=["R1"])


def record(*attempts: list[Claim], case_id: str = "dev-001") -> RunRecord:
    return RunRecord(
        case_id=case_id,
        guard_medical=False,
        analysis=EMPTY,
        evidence=EVIDENCE,
        attempts=list(attempts),
        final_claims=list(attempts[-1]) if attempts else [],
    )


def test_natural_pairs_keep_only_claims_that_pass_deterministic_checks_and_dedupe() -> None:
    pairs = natural_pairs([record([C1, BAD], [C1, C2, CK])])

    assert [p.claim_text for p in pairs] == [C1.text, C2.text, CK.text]
    assert len({p.pair_id for p in pairs}) == 3
    assert [e.id for e in pairs[0].evidence] == ["R1"]


def test_pair_ids_are_stable_across_calls() -> None:
    first = natural_pairs([record([C1, C2])])
    assert [p.pair_id for p in first] == [p.pair_id for p in natural_pairs([record([C1, C2])])]


def test_strata_follow_the_evidence_type() -> None:
    by_text = {p.claim_text: p.stratum for p in natural_pairs([record([C1, C2, C3, CK])])}

    assert by_text[C1.text] == "confirmed"
    assert by_text[C2.text] == "possible_or_conditional"
    assert by_text[C3.text] == "possible_or_conditional"
    assert by_text[CK.text] == "knowledge"


def test_mixed_evidence_goes_to_the_strictest_stratum() -> None:
    items = [
        PairEvidence(
            id="R1", source_type="regulation", ingredient="a", text="t", confidence="confirmed"
        ),
        PairEvidence(
            id="R2", source_type="regulation", ingredient="b", text="t", confidence="possible"
        ),
    ]

    assert stratum_of(items) == "possible_or_conditional"


def test_injected_errors_are_labelled_false_and_pass_the_deterministic_checks() -> None:
    injected = injected_pairs([record([C1, C2, C3, CK])], seed=1)

    wrong = [i for i in injected if not i.expected_supported]
    # 약화(확정을 "해당 가능성"으로) 문장은 D10이 잡으므로 주입 표본에 없다.
    # 바꿀 근거는 무작위로 하나를 고르고 걸리면 버리므로, 여러 시드의 합집합으로 본다.
    kinds = {
        i.kind
        for seed in range(10)
        for i in injected_pairs([record([C1, C2, C3, CK])], seed=seed)
        if not i.expected_supported
    }
    assert kinds == {"swap_evidence", "swap_name", "drop_condition", "flip_category"}
    for item in wrong:
        claim = Claim(
            text=item.pair.claim_text, polarity="caution", source_ids=item.pair.source_ids
        )
        issues = [i for i in deterministic_checks([claim], EVIDENCE, EMPTY) if i.code != "D3"]
        assert issues == [], (item.kind, item.pair.claim_text, issues)


def test_verbatim_evidence_is_a_supported_positive_control() -> None:
    controls = [i for i in injected_pairs([record([C1])], seed=1) if i.kind == "verbatim"]

    assert controls and all(i.expected_supported for i in controls)
    assert all(i.pair.claim_text == i.pair.evidence[0].text for i in controls)


def test_swapped_evidence_always_comes_from_a_different_ingredient() -> None:
    for item in injected_pairs([record([C1, C2, C3, CK])], seed=3):
        if item.kind == "swap_evidence":
            names = [e.ingredient for e in item.pair.evidence]
            assert all(n not in item.pair.claim_text for n in names)


def test_judge_batch_maps_verdicts_and_marks_missing_ones() -> None:
    pairs = natural_pairs([record([C1, C2])])
    llm = FakeLLM([JudgeOutput(verdicts=[Verdict(index=0, supported=False, reason="x")])])

    verdicts = judge_batch(llm, pairs, JUDGE_PROMPT)

    assert verdicts == {pairs[0].pair_id: False, pairs[1].pair_id: None}
    user = llm.calls[0].messages[1].content
    assert C1.text in user and EVIDENCE[0].text in user


def test_consistency_counts_flips_and_pairwise_agreement() -> None:
    runs = [{"a": True, "b": True}, {"a": True, "b": False}, {"a": True, "b": True}]

    metrics = consistency_metrics(runs)

    assert metrics["items"] == 2 and metrics["flipped"] == 1
    assert metrics["unanimous_rate"] == pytest.approx(0.5)
    # a: 3쌍 모두 일치, b: (T,F),(T,T),(F,T) 중 1쌍 일치 → (3+1)/6
    assert metrics["pairwise_agreement"] == pytest.approx(4 / 6)


def test_consistency_treats_a_missing_verdict_as_a_different_answer() -> None:
    metrics = consistency_metrics([{"a": True}, {"a": None}])

    assert metrics["flipped"] == 1 and metrics["missing"] == 1


def test_injected_summary_reports_detection_by_kind() -> None:
    injected = injected_pairs([record([C1, C2, C3, CK])], seed=1)
    verdicts = {i.pair.pair_id: (True if i.expected_supported else False) for i in injected}
    first_wrong = next(i for i in injected if not i.expected_supported)
    verdicts[first_wrong.pair.pair_id] = True  # 하나를 놓친다

    summary = summarize_injected(injected, verdicts)

    total = sum(not i.expected_supported for i in injected)
    assert summary["detected"] == {"hit": total - 1, "total": total}
    assert (
        summary["by_kind"][first_wrong.kind]["hit"]
        == summary["by_kind"][first_wrong.kind]["total"] - 1
    )
    assert summary["over_rejected"]["hit"] == 0


def test_judge_pair_model_round_trips_through_json() -> None:
    [pair] = natural_pairs([record([C1])])
    assert JudgePair.model_validate_json(pair.model_dump_json()) == pair


SPILL = Claim(
    text="알파성분은 해당 가능성이 있어 확인이 필요하다.", polarity="caution", source_ids=["R1"]
)


def test_real_spill_pairs_come_from_first_drafts_and_are_labelled_unsupported() -> None:
    spills = spill_pairs([record([SPILL, C2], [C1]), record([C1], [SPILL], case_id="dev-002")])

    assert [(i.pair.case_id, i.pair.claim_text, i.kind, i.expected_supported) for i in spills] == [
        ("dev-001", SPILL.text, "real_spill", False)
    ]


def test_real_spill_is_reported_apart_from_the_injected_errors() -> None:
    injected = injected_pairs([record([C1, C2, C3, CK])], seed=1)
    spills = spill_pairs([record([SPILL])])
    verdicts = {i.pair.pair_id: i.expected_supported for i in injected}
    verdicts[spills[0].pair.pair_id] = True  # 놓침

    summary = summarize_injected(injected + spills, verdicts)

    assert summary["real_spill"] == {"hit": 0, "total": 1}
    assert summary["detected"]["hit"] == summary["detected"]["total"]
    assert "real_spill" not in summary["by_kind"]


def test_judge_batch_can_keep_the_reasons() -> None:
    [pair] = natural_pairs([record([C1])])
    llm = FakeLLM([JudgeOutput(verdicts=[Verdict(index=0, supported=False, reason="이유")])])
    reasons: dict[str, str] = {}

    judge_batch(llm, [pair], JUDGE_PROMPT, reasons=reasons)

    assert reasons == {pair.pair_id: "이유"}
