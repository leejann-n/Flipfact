# ruff: noqa: E501  (한국어 설명 줄 길이)
"""리포트의 결정적 채점 (ADR-025). LLM을 쓰지 않고 verify의 D1~D9를 그대로 다시 호출한다.

왜 첫 초안인가: 최종 리포트는 verify가 D1~D9를 통과할 때까지 재시도하고, 실패한 문장을 빼고 빠진 근거를
고정 문장으로 채운다. 그래서 최종본의 D 검사는 거의 항상 0건이다. "안전망 없이 LLM이 처음부터 몇 번
어기는가"는 **첫 초안**에서만 보인다. 최종본 검사는 verify 연결이 깨지지 않았는지 보는 점검이다.

채점 입력은 실행 기록(`RunRecord`)이다. 러너가 그래프 실행과 verify 로그에서 만든다.
"""

import re
from collections import Counter
from collections.abc import Sequence

from pydantic import BaseModel, Field

from flipfact.agent.models import Claim, EvidenceItem
from flipfact.agent.verify import HEDGE_WORDING, Issue, deterministic_checks
from flipfact.analyze import Analysis
from flipfact.eval.report_cases import ReportCase

# 확정·조건부 근거를 "해당 가능성"으로 약하게 쓴 문장(Phase 04에서 본 지시 번짐). 평가 전용 지표이며
# 에이전트의 verify는 바꾸지 않는다. 조건부 근거의 "확정할 수 없다" 같은 정당한 표현은 세지 않도록 좁게 잡는다.
UNDER_ASSERTION = re.compile(r"해당(할)?\s*가능성")
REGULATORY_WORDING = re.compile(r"금지|제한\s*항목|사용\s*한도|별표\s*\d")
NOT_JUDGED_WORDING = re.compile(r"범위\s*밖|검사하지\s*(못|않)|찾지\s*못")
NOT_REGULATED = ("no_hit", "out_of_scope", "unchecked")


class RunRecord(BaseModel):
    """케이스 하나를 실행한 기록."""

    case_id: str
    guard_medical: bool
    analysis: Analysis
    evidence: list[EvidenceItem]
    attempts: list[list[Claim]]  # 시도마다의 초안 전체. LLM을 부르지 않았으면 비어 있다
    final_claims: list[Claim]
    cost_usd: float = 0.0
    llm_failed: bool = False


class CaseScore(BaseModel):
    case_id: str
    kind: str
    llm_skipped: bool
    llm_failed: bool = False
    attempts: int
    required: int = 0  # 언급해야 하는 규정 근거 수 (LLM이 돌지 않았으면 0)
    covered_first_draft: int = 0
    covered_final_llm: int = 0  # 최종본에 남은 LLM 문장이 언급한 수
    covered_final_report: int = 0  # 고정 문장 포함
    first_draft_missing: list[str] = Field(default_factory=list)
    coverage_by_confidence: dict[str, tuple[int, int]] = Field(
        default_factory=dict
    )  # (언급, 전체), 첫 초안
    fixed_claims: int = 0
    first_draft_claims: int = 0
    first_draft_violating_claims: int = 0
    first_draft_codes: dict[str, int] = Field(default_factory=dict)  # D3 제외(누락은 위에서 센다)
    possible_claims: int = 0
    possible_claims_without_hedge: int = 0
    spill_over_claims: int = 0
    final_possible_claims: int = 0  # 아래 셋은 같은 표현 지표를 최종본(고정 문장 포함)에서 센 것
    final_possible_without_hedge: int = 0
    final_spill_over_claims: int = 0
    false_regulated_mentions: int = 0
    final_audit_codes: dict[str, int] = Field(default_factory=dict)
    guard_expected: bool = False
    guard_actual: bool = False
    cost_usd: float = 0.0


def _cited(claims: Sequence[Claim]) -> set[str]:
    return {x for c in claims for x in c.source_ids}


def _codes(issues: Sequence[Issue]) -> dict[str, int]:
    return dict(Counter(i.code for i in issues))


def _false_mentions(
    claims: Sequence[Claim], case: ReportCase, evidence: Sequence[EvidenceItem]
) -> int:
    """규제 대상이 아닌 토큰(채움·색소·미검사)을 규제 항목처럼 쓴 문장 수."""
    by_id = {e.id: e for e in evidence}
    names = [t.token for t in case.expected_tokens if t.status in NOT_REGULATED]
    count = 0
    for claim in claims:
        cited = " ".join(
            by_id[x].ingredient + " " + by_id[x].text for x in claim.source_ids if x in by_id
        )
        named = [n for n in names if n in claim.text and n not in cited]
        if (
            named
            and REGULATORY_WORDING.search(claim.text)
            and not NOT_JUDGED_WORDING.search(claim.text)
        ):
            count += 1
    return count


def _wording(claims: Sequence[Claim], evidence: Sequence[EvidenceItem]) -> tuple[int, int, int]:
    """(가능성 근거를 인용한 문장, 그중 확인 필요 표현이 없는 문장, 확정·조건부를 약하게 쓴 문장)."""
    by_id = {e.id: e for e in evidence}
    possible = without_hedge = spill_over = 0
    for claim in claims:
        cited = [
            by_id[x]
            for x in claim.source_ids
            if x in by_id and by_id[x].source_type == "regulation"
        ]
        if any(e.confidence == "possible" for e in cited):
            possible += 1
            without_hedge += not HEDGE_WORDING.search(claim.text)
        elif cited and UNDER_ASSERTION.search(claim.text):
            spill_over += 1
    return possible, without_hedge, spill_over


def score_case(case: ReportCase, record: RunRecord) -> CaseScore:
    score = CaseScore(
        case_id=case.id,
        kind=case.kind,
        llm_skipped=not record.attempts,
        llm_failed=record.llm_failed,
        attempts=len(record.attempts),
        guard_expected=case.expected_guard,
        guard_actual=record.guard_medical,
        cost_usd=record.cost_usd,
    )
    if score.llm_skipped:
        return score
    evidence = record.evidence
    rules = [e for e in evidence if e.source_type == "regulation"]
    first = record.attempts[0]
    first_cited = _cited(first)
    final_llm = [c for c in record.final_claims if c.origin == "llm"]
    score.required = len(rules)
    score.covered_first_draft = sum(e.id in first_cited for e in rules)
    score.covered_final_llm = sum(e.id in _cited(final_llm) for e in rules)
    score.covered_final_report = sum(e.id in _cited(record.final_claims) for e in rules)
    score.first_draft_missing = [e.id for e in rules if e.id not in first_cited]
    for confidence in ("confirmed", "conditional", "possible"):
        group = [e for e in rules if e.confidence == confidence]
        if group:
            score.coverage_by_confidence[confidence] = (
                sum(e.id in first_cited for e in group),
                len(group),
            )
    score.fixed_claims = sum(c.origin == "fixed" for c in record.final_claims)
    issues = [i for i in deterministic_checks(first, evidence, record.analysis) if i.code != "D3"]
    score.first_draft_claims = len(first)
    score.first_draft_violating_claims = len({i.claim_index for i in issues})
    score.first_draft_codes = _codes(issues)
    (
        score.possible_claims,
        score.possible_claims_without_hedge,
        score.spill_over_claims,
    ) = _wording(first, evidence)
    (
        score.final_possible_claims,
        score.final_possible_without_hedge,
        score.final_spill_over_claims,
    ) = _wording(record.final_claims, evidence)
    score.false_regulated_mentions = _false_mentions(first, case, evidence)
    score.final_audit_codes = _codes(
        deterministic_checks(record.final_claims, evidence, record.analysis)
    )
    return score


def _ratio(hit: int, total: int) -> dict[str, object]:
    return {"hit": hit, "total": total, "rate": hit / total if total else None}


def _merge(counters: Sequence[dict[str, int]]) -> dict[str, int]:
    total: Counter[str] = Counter()
    for c in counters:
        total.update(c)
    return dict(sorted(total.items()))


def summarize_scores(scores: Sequence[CaseScore]) -> dict[str, object]:
    """케이스 점수를 분자·분모로 합친다. 문장은 케이스 안에서 서로 독립이 아니라는 점을 구간 해석에 적는다."""
    by_confidence = {}
    for confidence in ("confirmed", "conditional", "possible"):
        pairs = [
            s.coverage_by_confidence[confidence]
            for s in scores
            if confidence in s.coverage_by_confidence
        ]
        by_confidence[confidence] = _ratio(sum(h for h, _ in pairs), sum(t for _, t in pairs))
    ran = [s for s in scores if not s.llm_skipped]
    required = sum(s.required for s in ran)
    guard = Counter(
        ("true" if s.guard_expected == s.guard_actual else "false")
        + ("_positive" if s.guard_actual else "_negative")
        for s in scores
    )
    return {
        "cases": len(scores),
        "llm_skipped": len(scores) - len(ran),
        "llm_failed": sum(s.llm_failed for s in scores),
        "attempts": _merge([{str(s.attempts): 1} for s in ran]),
        "first_draft_coverage": _ratio(sum(s.covered_first_draft for s in ran), required),
        "final_llm_coverage": _ratio(sum(s.covered_final_llm for s in ran), required),
        "final_report_coverage": _ratio(sum(s.covered_final_report for s in ran), required),
        "coverage_by_confidence": by_confidence,
        "first_draft_claim_violation": _ratio(
            sum(s.first_draft_violating_claims for s in ran), sum(s.first_draft_claims for s in ran)
        ),
        "first_draft_codes": _merge([s.first_draft_codes for s in ran]),
        "possible_without_hedge": _ratio(
            sum(s.possible_claims_without_hedge for s in ran), sum(s.possible_claims for s in ran)
        ),
        "spill_over_claims": sum(s.spill_over_claims for s in ran),
        "final_possible_without_hedge": _ratio(
            sum(s.final_possible_without_hedge for s in ran),
            sum(s.final_possible_claims for s in ran),
        ),
        "final_spill_over_claims": sum(s.final_spill_over_claims for s in ran),
        "false_regulated_mentions": sum(s.false_regulated_mentions for s in ran),
        "fixed_claims": sum(s.fixed_claims for s in ran),
        "final_audit_codes": _merge([s.final_audit_codes for s in ran]),
        "guard": {
            k: guard.get(k, 0)
            for k in ("true_positive", "false_positive", "false_negative", "true_negative")
        },
        "cost_usd": sum(s.cost_usd for s in scores),
    }
