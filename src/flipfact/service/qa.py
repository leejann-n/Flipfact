"""후속 질문에 근거를 보여준다. LLM이 답을 새로 쓰지 않는다 (Phase 09).

질문이 가리키는 성분을 찾아 그 성분의 규정 판정과 지식 근거를 그대로 낸다. 의료 질문에는 기존
가드의 고정 안내를 붙인다. 대화 상태(직전 분석, 마지막으로 말한 성분)는 호출하는 쪽이 세션
메모리에 들고 있고 서버에 저장하지 않는다.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel

from flipfact.agent.guardrails import check_medical, medical_notice
from flipfact.agent.models import DISCLAIMER
from flipfact.analyze import NO_EVIDENCE, NOT_IDENTIFIED, Analysis, TokenAnalysis
from flipfact.rag.retriever import Evidence
from flipfact.regulation.models import Violation
from flipfact.service.analysis import AnalysisService
from flipfact.service.knowledge import ingredient_knowledge
from flipfact.service.models import AnalysisRequest

ASK_WHICH = "어느 성분인지 이름을 알려 주세요."
_REFERENCE = re.compile(r"그\s*성분|그거|그게|그건|이\s*성분|이거|아까|방금")
_PARTICLE = re.compile(r"(은|는|이|가|을|를|의|에|도|랑|과|와|이랑|은요|는요)$")


@dataclass
class DialogState:
    analysis: Analysis | None = None  # 직전 분석
    focus: list[str] = field(default_factory=list)  # 마지막으로 답한 성분 표기


class AnsweredIngredient(BaseModel):
    name: str
    status: str
    violations: list[Violation]
    knowledge: list[Evidence]
    note: str = ""  # 식별하지 못했거나 근거가 없을 때


class QaAnswer(BaseModel):
    message: str
    ingredients: list[AnsweredIngredient]
    medical_notice: str | None = None
    disclaimer: str = DISCLAIMER


def _squash(text: str) -> str:
    return "".join(text.split()).lower()


def _named(question: str, tokens: list[TokenAnalysis]) -> list[TokenAnalysis]:
    """직전 분석의 성분 중 질문에 이름이 든 것. 더 긴 이름에 포함되는 이름은 뺀다."""
    squashed = _squash(question)
    hits = [t for t in tokens if _squash(t.text) and _squash(t.text) in squashed]
    return [
        t
        for t in hits
        if not any(
            o is not t and _squash(t.text) != _squash(o.text) and _squash(t.text) in _squash(o.text)
            for o in hits
        )
    ]


def _from_words(service: AnalysisService, question: str) -> list[TokenAnalysis]:
    """분석 없이 물었을 때: 질문의 낱말 중 이름이 정확히 맞는 성분을 분석한다."""
    names: list[str] = []
    for word in re.findall(r"[0-9A-Za-z가-힣-]+", question):
        for candidate in (word, _PARTICLE.sub("", word)):
            if candidate and service.normalizer.match(candidate).stage == "exact":
                names.append(candidate)
                break
    if not names:
        return []
    request = AnalysisRequest(text=", ".join(dict.fromkeys(names)), mode="deterministic")
    return service.analyze(request).analysis.tokens


def _find(
    service: AnalysisService, text: str, previous: list[TokenAnalysis]
) -> list[TokenAnalysis]:
    return _named(text, previous) or _from_words(service, text)


def answer_question(
    service: AnalysisService,
    question: str,
    state: DialogState,
    *,
    mentioned: Sequence[str] = (),
) -> QaAnswer:
    """`mentioned`는 라우터가 고른 성분 표기다. 질문에 이름이 없을 때만 쓰고 똑같이 대조한다."""
    question = service.check_text(question)
    previous = state.analysis.tokens if state.analysis else []
    tokens = _find(service, question, previous)
    if not tokens and mentioned:
        tokens = _find(service, ", ".join(mentioned), previous)
    if not tokens and _REFERENCE.search(question):
        tokens = [t for t in previous if t.text in state.focus]
        if not tokens and state.focus:  # 분석 없이 물어본 성분은 직전 분석에 없다
            request = AnalysisRequest(text=", ".join(state.focus), mode="deterministic")
            tokens = service.analyze(request).analysis.tokens
    notice = medical_notice(check_medical(question))
    if not tokens:
        flagged = state.analysis.flagged() if state.analysis else []
        listed = (
            f" 직전 분석에서 걸린 성분: {', '.join(t.text for t in flagged)}" if flagged else ""
        )
        return QaAnswer(message=ASK_WHICH + listed, ingredients=[], medical_notice=notice)
    state.focus = [t.text for t in tokens]
    return QaAnswer(
        message="공식 자료에서 확인한 내용입니다.",
        ingredients=[_answer(service, question, t) for t in tokens],
        medical_notice=notice,
    )


def _answer(service: AnalysisService, question: str, token: TokenAnalysis) -> AnsweredIngredient:
    ingredient_id, knowledge, note = token.match.ingredient_id, [], ""
    if not ingredient_id or token.match.is_uncertain:
        note = NOT_IDENTIFIED
    else:
        if service.retriever is not None:
            knowledge = ingredient_knowledge(service.retriever, ingredient_id, question)
        note = "" if knowledge else NO_EVIDENCE
    return AnsweredIngredient(
        name=token.text,
        status=token.check.status,
        violations=token.check.violations,
        knowledge=knowledge,
        note=note,
    )
