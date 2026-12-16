"""성분표 텍스트 → 정규화 → 규정 검사 → 관련 지식. LLM을 쓰지 않는다. (Phase 03 K9, M1 데모)

모든 판정은 결정적 도구(정규화 매처, 규정 검사기, 검색)가 하고, 이 모듈은 결과를 이어 붙이기만 한다.
지식은 규정 검사에 걸린 토큰의 성분에 대해서만 찾는다(`all_knowledge=True`면 확실히 식별된 전부).
지식이 없는 성분은 "공식 근거 없음"으로 표시한다. 빈자리를 지어서 채우지 않는다.
"""

from collections.abc import Sequence
from typing import Protocol

from pydantic import BaseModel

from flipfact.normalize.models import MatchResult
from flipfact.normalize.parser import parse_ingredients
from flipfact.rag.retriever import Evidence, Retriever
from flipfact.regulation.checker import RuleChecker
from flipfact.regulation.models import CheckReport, TokenInput, TokenResult

KNOWLEDGE_QUERY = "사용기준과 주의사항"
NO_EVIDENCE = "공식 근거 없음"
NOT_IDENTIFIED = "성분을 확실히 식별하지 못해 지식을 찾지 않았다"


class Normalizer(Protocol):
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult: ...


class TokenAnalysis(BaseModel):
    text: str
    match: MatchResult
    check: TokenResult
    evidence: list[Evidence] = []
    no_knowledge: bool = False  # 성분은 식별됐지만 지식 문서가 없다
    not_identified: bool = False  # 규정 검사에는 걸렸지만 성분을 확실히 식별하지 못했다


class Analysis(BaseModel):
    tokens: list[TokenAnalysis]
    report: CheckReport

    def unchecked(self) -> list[TokenAnalysis]:
        return [t for t in self.tokens if t.check.status == "unchecked"]

    def flagged(self) -> list[TokenAnalysis]:
        return [
            t for t in self.tokens if t.check.status in ("confirmed", "conditional", "possible")
        ]


def analyze_text(
    text: str,
    normalizer: Normalizer,
    checker: RuleChecker,
    retriever: Retriever | None = None,
    *,
    all_knowledge: bool = False,
) -> Analysis:
    parsed = parse_ingredients(text)
    matches = [normalizer.match(t.text, t.alternatives) for t in parsed]
    report = checker.check(
        [TokenInput(raw=t.text, match=m) for t, m in zip(parsed, matches, strict=True)]
    )
    tokens = [
        TokenAnalysis(text=t.text, match=m, check=r)
        for t, m, r in zip(parsed, matches, report.tokens, strict=True)
    ]
    if retriever is not None:
        for item in tokens:
            _attach_knowledge(item, retriever, all_knowledge)
    return Analysis(tokens=tokens, report=report)


def _attach_knowledge(item: TokenAnalysis, retriever: Retriever, all_knowledge: bool) -> None:
    ingredient_id = item.match.ingredient_id
    flagged = item.check.status in ("confirmed", "conditional", "possible")
    if not (flagged or all_knowledge):
        return
    if ingredient_id is None or item.match.is_uncertain:
        item.not_identified = True  # 조용히 비워 두면 "지식이 없다"로 오해한다
        return
    result = retriever.retrieve(KNOWLEDGE_QUERY, ingredient_ids=[ingredient_id])
    item.evidence = result.evidence
    item.no_knowledge = bool(result.without_knowledge)


def format_analysis(analysis: Analysis, *, max_flagged: int | None = None) -> str:
    lines = [analysis.report.summary(), ""]
    flagged: Sequence[TokenAnalysis] = analysis.flagged()
    if max_flagged is not None:
        flagged = flagged[:max_flagged]
    for item in flagged:
        lines.append(f"■ {item.text} [{item.check.status}]")
        for v in item.check.violations:
            kind = "금지(별표 1)" if v.type == "prohibited" else "제한(별표 2)"
            lines.append(
                f"  - {kind} {v.rule_name} ({v.status}, {v.matched_by}) 근거: {v.source_id}"
            )
            if v.conditional:
                lines.append(f"    조건부, 전성분표로 판단 불가: {v.condition_text}")
            elif v.limit_raw:
                lines.append(f"    사용한도: {v.limit_raw}")
            if v.uncertainty:
                lines.append(f"    ※ {v.uncertainty}")
        lines += _knowledge_lines(item)
    for item in analysis.tokens:
        if item.check.status == "out_of_scope":
            lines.append(f"□ {item.text}: {item.check.reason}")
    lines += unchecked_lines(analysis)
    return "\n".join(lines)


def unchecked_lines(analysis: "Analysis") -> list[str]:
    """검사하지 못한 토큰을 이유와 후보(참고, 판정 아님)와 함께 보여 준다. UI도 같은 자료를 쓴다."""
    lines = []
    for item in analysis.unchecked():
        line = f"△ 검사하지 못함: {item.text} — {item.check.reason}"
        if item.check.candidates:
            line += f" (후보: {', '.join(item.check.candidates)} — 참고, 판정 아님)"
        lines.append(line)
    return lines


def _knowledge_lines(item: TokenAnalysis) -> list[str]:
    if item.not_identified:
        return [f"  지식: {NOT_IDENTIFIED}"]
    if item.no_knowledge:
        return [f"  지식: {NO_EVIDENCE}"]
    lines = []
    for e in item.evidence:
        lines.append(f"  지식({e.section}): " + e.text.split("\n", 1)[-1].replace("\n", " / "))
        lines.append(f"    출처: {', '.join(e.source_urls)}")
    return lines
