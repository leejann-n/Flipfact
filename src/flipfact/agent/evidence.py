# ruff: noqa: E501  (한국어 설명 줄 길이)
"""도구 결과(`Analysis`)를 LLM에게 줄 근거 목록으로 바꾼다. 결정적이며 LLM을 쓰지 않는다.

- 규정 근거(R): 규정 검사에 걸린 토큰(확정·조건부·가능)의 위반 항목마다 하나.
- 지식 근거(K): 그 토큰의 성분에 대해 검색된 지식 chunk마다 하나.
- **검사하지 못한 토큰의 후보 성분은 근거를 만들지 않는다**(ADR-012: 후보는 참고, 판정이 아니다).
  색소(범위 밖)와 지식이 없는 성분도 근거가 없다. 그래서 LLM은 그것들을 인용할 수 없다.
"""

from flipfact.agent.models import Confidence, EvidenceItem
from flipfact.analyze import Analysis, TokenAnalysis
from flipfact.regulation.display import MATCHED_BY_LABEL, annex_label, display_limit
from flipfact.regulation.models import Violation

STATUS_LABEL = {"confirmed": "확정", "possible": "해당 가능성(확인 필요)"}


def confidence_of(v: Violation) -> Confidence:
    if v.status == "possible":
        return "possible"
    return "conditional" if v.conditional else "confirmed"


def violation_text(token: str, v: Violation) -> str:
    kind = "금지" if v.type == "prohibited" else "제한"
    parts = [
        f"성분표의 '{token}'는 {annex_label(v.annex, v.category)}의 {kind} 항목 '{v.rule_name}'에 해당한다"
        f"({STATUS_LABEL[v.status]}. 연결 방식: {MATCHED_BY_LABEL[v.matched_by]})."
    ]
    if v.conditional:
        parts.append(f"조건부 금지이며 조건은 전성분표로 판단할 수 없다. 조건: {v.condition_text}.")
    elif v.limit_raw:
        parts.append(
            f"사용한도: {display_limit(v.limit_raw)}. 함량은 전성분표로 확인할 수 없어 한도 준수 여부는 판단하지 못한다."
        )
    if v.condition:
        parts.append(f"비고: {v.condition}.")
    if v.uncertainty:
        parts.append(v.uncertainty)
    return " ".join(parts)


def build_evidence(analysis: Analysis) -> list[EvidenceItem]:
    items: list[EvidenceItem] = []
    r_count = k_count = 0
    seen: set[tuple[str, str]] = set()
    for token in analysis.flagged():
        for v in token.check.violations:
            key = (token.text, v.source_id)
            if key in seen:
                continue
            seen.add(key)
            r_count += 1
            items.append(
                EvidenceItem(
                    id=f"R{r_count}",
                    source_type="regulation",
                    ingredient=token.text,
                    text=violation_text(token.text, v),
                    source_ref=v.source_id,
                    confidence=confidence_of(v),
                )
            )
        for ev in _knowledge(token):
            k_count += 1
            items.append(
                EvidenceItem(
                    id=f"K{k_count}",
                    source_type="knowledge",
                    ingredient=token.text,
                    text=ev.text,
                    source_ref=ev.chunk_id,
                    url=ev.source_urls[0] if ev.source_urls else None,
                )
            )
    return items


def _knowledge(token: TokenAnalysis):  # type: ignore[no-untyped-def]
    if token.not_identified:
        return []
    if token.match.is_uncertain and not token.knowledge_via_rule:
        return []  # 규칙으로 확정된 경우만 정규화가 불확실해도 쓴다(ADR-021)
    return token.evidence
