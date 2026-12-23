"""리포트를 화면에 보여 줄 데이터로 바꾼다. 새 판단 없이 이미 있는 판정·근거를 정리만 한다.

화면 순서(위에서 아래): 요약 한 줄 → 판정 카드 → 내가 표시한 정보 → 투명성 → AI 설명(접힘) → 하단.
판정 카드는 코드가 만든 규정 판정이고, AI 설명은 그 뒤에 접어 둔다(설명이 먼저 읽히지 않게).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Literal, get_args

from pydantic import BaseModel

from flipfact import config
from flipfact.agent.graph import EXCLUDED_NOTE_PREFIX
from flipfact.agent.models import AnalysisReport, EvidenceItem
from flipfact.analyze import TokenAnalysis
from flipfact.regulation.display import MATCHED_BY_LABEL, annex_label, display_limit
from flipfact.regulation.models import Violation

EMPTY_CARDS_MESSAGE = "고시 별표 1·2에 해당하는 성분을 찾지 못했습니다. 안전하다는 뜻은 아닙니다."
STATUS_ORDER = ("confirmed", "conditional", "possible")
STATUS_LABEL = {"confirmed": "확정", "conditional": "조건부", "possible": "가능"}
STATUS_NOTE = {
    "conditional": "조건부 금지입니다. 조건은 전성분표로 판단할 수 없어 '확정'이라 하지 않습니다.",
    "possible": "해당 가능성이 있어 확인이 필요합니다. 확정이 아닙니다.",
}
NO_AI_TITLE = "AI 설명 없음 · 판정과 근거만 제공"
# 도장은 규정 종류를 쓴다. 확정·조건부·가능은 규칙에 맞는지의 확실성이라 카드 안의 작은 글자다.
StampKind = Literal["prohibited", "conditional", "limit"]
STAMP_PROHIBITED = "금지"
STAMP_CONDITIONAL = "조건부 금지"
STAMP_LIMIT = "사용한도"


class RuleView(BaseModel):
    kind: Literal["금지", "제한"]
    conditional: bool = False  # 조건부 금지 항목인가
    label: str  # 별표 1 / 별표 2(보존제)
    name: str  # 별표 항목 이름
    limit: str | None
    limit_note: str  # 함량을 알 수 없다는 등 한계 안내
    condition_text: str | None  # 조건부 금지의 별표 원문 조건
    remark: str | None  # 별표 비고
    footnotes: list[str]
    matched_by: str
    source_id: str
    notice: str
    url: str


class CardView(BaseModel):
    token: str
    status: Literal["confirmed", "conditional", "possible"]
    status_label: str
    status_note: str
    stamp: StampKind  # 도장 종류(규정 종류). 판정 확실성(status)과 별개다
    stamp_word: str  # 도장에 쓰는 글자: 금지 / 조건부 금지 / 사용한도 1.0%
    stamp_condition: bool = False  # 사용한도에 값 말고 조건이 붙어 있다(라벨 위첨자에 * 를 붙인다)
    rules: list[RuleView]


class LabelToken(BaseModel):
    """맨 위 전성분 라벨의 성분 하나. 판정이 있으면 카드로, 검사하지 못했으면 점선으로 표시한다."""

    text: str
    kind: Literal["confirmed", "conditional", "possible", "unchecked", "plain"]
    card_index: int | None  # kind가 판정이면 `ReportView.cards`의 위치
    stamp: StampKind | None = None  # 판정이 있으면 그 카드의 도장 종류·글자 (라벨 옆 작은 글자)
    stamp_word: str | None = None
    stamp_condition: bool = False  # 카드의 stamp_condition과 같다


class SummaryItem(BaseModel):
    """요약의 칸 하나(숫자 칩). 라벨 글자와 성분 수."""

    key: str
    label: str
    count: int


class SummaryView(BaseModel):
    """요약. 규정 종류별 성분 수다(도장과 같은 기준, 내부 판정 확정·조건부·가능이 아니다)."""

    total: int
    limit: int  # 사용한도(별표 2 제한)
    conditional: int  # 조건부 금지
    prohibited: int  # 금지
    no_hit: int  # 규정 해당 없음
    unchecked: int  # 검사 못함
    out_of_scope: int  # 범위 밖(있을 때만 줄에 나온다)
    needs_check: int  # 불확실한 매칭(가능). 위 종류별 칸에도 이미 들어 있다
    items: list[SummaryItem]  # 화면의 숫자 칩. 범위 밖·확인 필요는 있을 때만 들어 있다
    line: str  # 같은 칸을 글자 한 줄로 이은 것(스크린리더 설명·텍스트 대체)


class UncheckedView(BaseModel):
    token: str
    candidates: list[str]
    reason: str | None


class OutOfScopeView(BaseModel):
    token: str
    reason: str | None


class TransparencyView(BaseModel):
    unchecked: list[UncheckedView]
    out_of_scope: list[OutOfScopeView]
    no_knowledge: list[str]  # 규정에는 걸렸지만 공식 지식 문서가 없는 성분
    not_identified: list[str]
    no_hit: list[str]  # 규정 해당 없음: 별표 1·2에서 찾지 못한 성분 (안전하다는 뜻이 아니다)


class ClaimView(BaseModel):
    text: str
    source_ids: list[str]
    fixed: bool  # 코드가 만든 고정 문장


class ExplanationView(BaseModel):
    title: str
    llm_count: int
    claims: list[ClaimView]
    excluded: list[str]  # 검증에서 제외된 문장(확인 필요)
    other_notes: list[str]


class FootnoteView(BaseModel):
    id: str
    kind: Literal["규정", "지식"]
    ingredient: str
    text: str
    source: str
    url: str | None


class ReportView(BaseModel):
    label: list[LabelToken]
    summary: SummaryView
    medical_notice: str | None
    cards: list[CardView]
    empty_cards_message: str | None
    profile_notes: list[str]
    transparency: TransparencyView
    explanation: ExplanationView
    footnotes: list[FootnoteView]
    disclaimer: str


def build_report_view(report: AnalysisReport) -> ReportView:
    flagged = _flagged(report)
    cards = _cards(flagged)
    return ReportView(
        label=_label(report, flagged, cards),
        summary=_summary(report, flagged, cards),
        medical_notice=report.medical_notice,
        cards=cards,
        empty_cards_message=None if cards else EMPTY_CARDS_MESSAGE,
        profile_notes=report.profile_notes,
        transparency=_transparency(report),
        explanation=_explanation(report),
        footnotes=[_footnote(e) for e in report.evidence],
        disclaimer=report.disclaimer,
    )


def _summary(
    report: AnalysisReport, flagged: list[TokenAnalysis], cards: list[CardView]
) -> SummaryView:
    tokens = report.analysis.tokens
    by_stamp = {kind: sum(1 for c in cards if c.stamp == kind) for kind in get_args(StampKind)}
    count = {s: sum(1 for t in tokens if t.check.status == s) for s in ("no_hit", "unchecked")}
    values = {
        "total": len(tokens),
        "limit": by_stamp["limit"],
        "conditional": by_stamp["conditional"],
        "prohibited": by_stamp["prohibited"],
        "no_hit": count["no_hit"],
        "unchecked": count["unchecked"],
        "out_of_scope": sum(1 for t in tokens if t.check.status == "out_of_scope"),
        "needs_check": sum(1 for t in flagged if t.check.status == "possible"),
    }
    items = summary_items(**values)
    return SummaryView(**values, items=items, line=_join_items(items))


def summary_items(
    *,
    total: int,
    limit: int,
    conditional: int,
    prohibited: int,
    no_hit: int,
    unchecked: int,
    out_of_scope: int,
    needs_check: int,
) -> list[SummaryItem]:
    """종류별 성분 수 칸. 범위 밖과 확인 필요는 있을 때만 붙인다."""
    items = [
        SummaryItem(key="total", label="성분", count=total),
        SummaryItem(key="limit", label=STAMP_LIMIT, count=limit),
        SummaryItem(key="conditional", label=STAMP_CONDITIONAL, count=conditional),
        SummaryItem(key="prohibited", label=STAMP_PROHIBITED, count=prohibited),
        SummaryItem(key="no_hit", label="규정 해당 없음", count=no_hit),
        SummaryItem(key="unchecked", label="검사 못함", count=unchecked),
    ]
    if out_of_scope:
        items.append(SummaryItem(key="out_of_scope", label="범위 밖", count=out_of_scope))
    if needs_check:
        items.append(SummaryItem(key="needs_check", label="확인 필요", count=needs_check))
    return items


def _join_items(items: list[SummaryItem]) -> str:
    return " · ".join(f"{i.label} {i.count}개" for i in items)


def summary_line(**counts: int) -> str:
    """종류별 성분 수 한 줄(칩과 같은 칸)."""
    return _join_items(summary_items(**counts))


def _flagged(report: AnalysisReport) -> list[TokenAnalysis]:
    """판정이 나온 성분을 확정→조건부→가능 순으로. 안정 정렬이라 같은 판정끼리는 성분표 순서다."""
    flagged = [t for t in report.analysis.tokens if t.check.status in STATUS_ORDER]
    return sorted(flagged, key=lambda t: STATUS_ORDER.index(t.check.status))


def _cards(flagged: list[TokenAnalysis]) -> list[CardView]:
    cards = []
    for t in flagged:
        rules = [_rule(v) for v in t.check.violations]
        stamp, word = stamp_for(rules)
        cards.append(
            CardView(
                token=t.text,
                status=t.check.status,  # type: ignore[arg-type]
                status_label=STATUS_LABEL[t.check.status],
                status_note=STATUS_NOTE.get(t.check.status, ""),
                stamp=stamp,
                stamp_word=word,
                stamp_condition=stamp == "limit" and has_limit_condition(rules),
                rules=rules,
            )
        )
    return cards


_PERCENT = re.compile(r"\d+(?:\.\d+)?\s*%")


def short_limit_values(limits: Iterable[str]) -> list[str]:
    """한도 원문들에서 퍼센트 값만 뽑아 서로 다른 값을 순서대로 돌려준다(`1.0 %` → `1.0%`).

    "소르빅애씨드로서 0.6%"의 조건 문장은 버린다. 긴 조건은 카드 안(앞면 줄·뒷면)에만 보인다.
    """
    found = (re.sub(r"\s+", "", m) for limit in limits for m in _PERCENT.findall(limit))
    return list(dict.fromkeys(found))


_LIMIT_SEPARATORS = re.compile(r"[\s/·,()]+")


def limit_has_condition(limit: str) -> bool:
    """한도 원문이 퍼센트 값 말고 다른 말(조건·기준 성분·적용 제품)을 담았는가. `1.0%`는 아니다."""
    rest = _LIMIT_SEPARATORS.sub("", _PERCENT.sub("", limit))
    return bool(rest)


def has_limit_condition(rules: list[RuleView]) -> bool:
    """사용한도 도장인 카드에서, 한도 원문에 조건이 붙은 규정이 하나라도 있는가."""
    if any(r.kind == "금지" for r in rules):
        return False  # 금지·조건부 금지 도장은 한도를 보여 주지 않는다
    return any(limit_has_condition(r.limit) for r in rules if r.limit)


def stamp_for(rules: list[RuleView]) -> tuple[StampKind, str]:
    """카드의 도장: 금지 > 조건부 금지 > 사용한도 순. 규정 종류만 보고 판정 확실성은 쓰지 않는다."""
    prohibited = [r for r in rules if r.kind == "금지"]
    if prohibited:
        if all(r.conditional for r in prohibited):
            return "conditional", STAMP_CONDITIONAL
        return "prohibited", STAMP_PROHIBITED
    limits = [r.limit for r in rules if r.limit]
    values = short_limit_values(limits)
    # 값이 여럿이거나 없거나, 값이 없는 한도가 섞여 있으면 도장은 종류만 쓴다(값은 카드 본문에 있다)
    if len(values) == 1 and all(short_limit_values([limit]) for limit in limits):
        return "limit", f"{STAMP_LIMIT} {values[0]}"
    return "limit", STAMP_LIMIT


def front_line(rule: RuleView) -> str:
    """카드 앞면의 한 줄: 별표 · 항목 이름 · (사용한도). 별표 원문 문구를 그대로 쓴다."""
    parts = [rule.label, rule.name]
    if rule.kind == "제한" and rule.limit:
        parts.append(f"{STAMP_LIMIT} {rule.limit}")
    line = " · ".join(parts)
    if rule.condition_text and rule.condition_text != rule.name:
        line += f" — 조건: {rule.condition_text}"
    return line


def _label(
    report: AnalysisReport, flagged: list[TokenAnalysis], cards: list[CardView]
) -> list[LabelToken]:
    card_of = {id(t): i for i, t in enumerate(flagged)}  # 같은 글자가 두 번 있어도 카드는 따로다
    out = []
    for t in report.analysis.tokens:
        status = t.check.status
        if status in STATUS_ORDER:
            index = card_of[id(t)]
            out.append(
                LabelToken(
                    text=t.text,
                    kind=status,  # type: ignore[arg-type]
                    card_index=index,
                    stamp=cards[index].stamp,
                    stamp_word=cards[index].stamp_word,
                    stamp_condition=cards[index].stamp_condition,
                )
            )
        else:
            kind = "unchecked" if status == "unchecked" else "plain"
            out.append(LabelToken(text=t.text, kind=kind, card_index=None))
    return out


def _rule(v: Violation) -> RuleView:
    return RuleView(
        kind="금지" if v.type == "prohibited" else "제한",
        conditional=v.conditional,
        label=annex_label(v.annex, v.category),
        name=v.rule_name,
        limit=display_limit(v.limit_raw) if v.limit_raw else None,
        limit_note=v.uncertainty or "",
        condition_text=v.condition_text,
        remark=display_limit(v.condition) if v.condition else None,
        footnotes=list(v.footnotes),
        matched_by=MATCHED_BY_LABEL.get(v.matched_by, v.matched_by),
        source_id=v.source_id,
        notice=f"{v.notice_no} (시행 {v.effective_date})",
        url=config.KNOWLEDGE_NOTICE_URL,
    )


def _transparency(report: AnalysisReport) -> TransparencyView:
    tokens: list[TokenAnalysis] = report.analysis.tokens
    return TransparencyView(
        unchecked=[
            UncheckedView(token=t.text, candidates=t.check.candidates, reason=t.check.reason)
            for t in tokens
            if t.check.status == "unchecked"
        ],
        out_of_scope=[
            OutOfScopeView(token=t.text, reason=t.check.reason)
            for t in tokens
            if t.check.status == "out_of_scope"
        ],
        no_knowledge=[t.text for t in report.analysis.flagged() if t.no_knowledge],
        not_identified=[t.text for t in report.analysis.flagged() if t.not_identified],
        no_hit=[t.text for t in tokens if t.check.status == "no_hit"],
    )


def _explanation(report: AnalysisReport) -> ExplanationView:
    evidence_ids = {e.id for e in report.evidence}
    llm = [c for c in report.claims if c.origin == "llm"]
    uncited = [c for c in llm if not c.source_ids or not set(c.source_ids) <= evidence_ids]
    excluded = [n for n in report.uncertainty_notes if n.startswith(EXCLUDED_NOTE_PREFIX)]
    other = [n for n in report.uncertainty_notes if not n.startswith(EXCLUDED_NOTE_PREFIX)]
    return ExplanationView(
        title=_explanation_title(len(llm), len(uncited), len(excluded)),
        llm_count=len(llm),
        claims=[
            ClaimView(text=c.text, source_ids=c.source_ids, fixed=c.origin != "llm")
            for c in report.claims
        ],
        excluded=excluded,
        other_notes=other,
    )


def _explanation_title(llm_count: int, uncited: int, excluded: int) -> str:
    """문장 수 · 근거 연결 · 검증 결과. 최종 리포트에 남은 AI 문장은 검증을 통과한 것이다."""
    if llm_count == 0:
        return NO_AI_TITLE
    parts = [f"AI 설명 {llm_count}문장"]
    parts.append("모두 근거 연결" if uncited == 0 else f"근거 연결 안 됨 {uncited}문장")
    parts.append("검증 통과")
    if excluded:
        parts.append(f"확인 필요 {excluded}건")
    return " · ".join(parts)


def _footnote(e: EvidenceItem) -> FootnoteView:
    regulation = e.source_type == "regulation"
    return FootnoteView(
        id=e.id,
        kind="규정" if regulation else "지식",
        ingredient=e.ingredient,
        text=e.text,
        source=e.source_ref,
        url=e.url or (config.KNOWLEDGE_NOTICE_URL if regulation else None),
    )
