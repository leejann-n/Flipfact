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

from flipfact import config
from flipfact.agent.guardrails import check_medical, medical_notice
from flipfact.agent.models import DISCLAIMER
from flipfact.analyze import NO_EVIDENCE, NOT_IDENTIFIED, Analysis, TokenAnalysis
from flipfact.rag.retriever import Evidence
from flipfact.regulation.models import Violation
from flipfact.service.analysis import AnalysisService
from flipfact.service.knowledge import ingredient_knowledge
from flipfact.service.models import AnalysisRequest

ASK_WHICH = "어느 성분인지 이름을 알려 주세요."
FOUND = "공식 자료에서 확인한 내용입니다."
NOTHING_FOUND = "공식 자료에서 확인한 근거가 없습니다."
UNRESOLVED = (
    "확인하지 못한 이름이 있습니다. 철자를 확인해 주세요. 찾지 못한 것이 안전하다는 뜻은 아닙니다."
)
NO_HIT_NOTE = (
    "식약처 고시 별표 1·2의 금지·사용제한 목록에서 찾지 못했습니다. 안전하다는 뜻은 아닙니다."
)
NOT_CHECKED_NOTE = "규정 검사를 하지 못했습니다. 안전하다는 뜻은 아닙니다."
_FLAGGED = ("confirmed", "conditional", "possible")
_REFERENCE = re.compile(r"그\s*성분|그거|그게|그건|이\s*성분|이거|아까|방금")
_PARTICLES = (
    "이랑|은요|는요|인데|은데|이야|이에요|예요|인가요|인가|이란|"
    "은|는|이|가|을|를|의|에|도|랑|과|와|만|요|야"
)
_PARTICLE = re.compile(rf"({_PARTICLES})$")
_NAME_CHAR = "0-9A-Za-z가-힣-"
# 낱말 하나. "1,2-헥산다이올"처럼 숫자 사이의 쉼표는 이름의 일부다
_WORD = re.compile(rf"(?:\d,(?=\d)|[{_NAME_CHAR}])+")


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
    rule_note: str = ""  # 규정에서 찾지 못했거나 검사하지 못했을 때. 안전하다는 말로 읽히지 않게


class QaAnswer(BaseModel):
    message: str
    ingredients: list[AnsweredIngredient]
    unresolved: list[str] = []  # 물었지만 확인하지 못한 이름
    medical_notice: str | None = None
    disclaimer: str = DISCLAIMER


def _squash(text: str) -> str:
    return "".join(text.split()).lower()


def _named(question: str, tokens: list[TokenAnalysis]) -> tuple[list[TokenAnalysis], str]:
    """직전 분석의 성분 중 질문에 **낱말로** 든 것과, 그 자리를 지운 나머지 질문.

    더 긴 이름 속의 일부("니트로글리세린"의 "글리세린")는 다른 성분이라 맞추지 않는다.
    """
    hits: list[TokenAnalysis] = []
    rest = question
    for token in sorted(tokens, key=lambda t: len(_squash(t.text)), reverse=True):
        name = _squash(token.text)
        if not name:
            continue
        pattern = (
            rf"(?<![{_NAME_CHAR}])"
            + r"\s*".join(re.escape(c) for c in name)
            + rf"(?=(?:{_PARTICLES})?(?![{_NAME_CHAR}]))"
        )
        rest, found = re.subn(pattern, " ", rest, flags=re.IGNORECASE)
        if found:
            hits.append(token)
    return hits, rest


def _lookup(service: AnalysisService, words: Sequence[str]) -> list[TokenAnalysis]:
    """낱말 가운데 성분으로 볼 수 있는 것. 사전에 정확히 있거나 규정에 걸리는 것만 받는다.

    금지 성분의 대부분은 성분 사전에 없고 별표에만 있어서, 사전 일치만 보면 놓친다.
    """
    variants = [
        [v for v in dict.fromkeys((w, _PARTICLE.sub("", w))) if v not in config.QA_GENERIC_WORDS]
        for w in words
    ]
    names = list(dict.fromkeys(v for group in variants for v in group if len(v) > 1))
    if not names:
        return []
    request = AnalysisRequest(
        text=", ".join(names[: config.QA_MAX_CANDIDATE_NAMES]), mode="deterministic"
    )
    tokens = service.analyze(request).analysis.tokens
    exact = {
        _squash(t.text) for t in tokens if t.match.stage == "exact" and not t.match.is_uncertain
    }
    accepted = {
        _squash(t.text): t for t in tokens if t.check.status in _FLAGGED or _squash(t.text) in exact
    }
    picked = (
        _pick([(_squash(v), _squash(v) in exact) for v in group], accepted) for group in variants
    )
    return list({_squash(t.text): t for t in picked if t is not None}.values())


def _pick[T](variants: Sequence[tuple[str, bool]], accepted: dict[str, T]) -> T | None:
    """한 낱말의 후보(원래, 조사 뗀 것 순) 중 하나. 사전에 정확히 있는 것, 없으면 조사 뗀 것."""
    hits = [(name, exact) for name, exact in variants if name in accepted]
    if not hits:
        return None
    return accepted[next((name for name, exact in hits if exact), hits[-1][0])]


def _find(
    service: AnalysisService,
    question: str,
    previous: list[TokenAnalysis],
    mentioned: Sequence[str],
) -> tuple[list[TokenAnalysis], list[str]]:
    """(찾은 성분, 확인하지 못한 이름). 직전 분석, 질문의 낱말, 라우터가 고른 이름을 합친다."""
    hits, rest = _named(question, previous)
    found = {_squash(t.text): t for t in [*hits, *_lookup(service, _WORD.findall(rest))]}
    squashed = _squash(question)
    unresolved = []
    for name in mentioned:
        key = _squash(name)
        # 질문에 없는 이름은 질문에서 아무것도 못 찾았을 때만 쓴다(문맥에서 덧붙인 것일 수 있다)
        if not key or _REFERENCE.search(name) or name in config.QA_GENERIC_WORDS:
            continue
        if key in found or (found and key not in squashed):
            continue
        matched = [t for t in previous if _squash(t.text) == key] or _lookup(service, [name])
        if matched:
            found.setdefault(_squash(matched[0].text), matched[0])
        else:
            unresolved.append(name)
    return list(found.values()), unresolved


def _focused(
    service: AnalysisService, previous: list[TokenAnalysis], focus: Sequence[str]
) -> list[TokenAnalysis]:
    """ "그 성분"이 가리키는 것. 분석 없이 물어본 성분은 직전 분석에 없어 다시 분석한다."""
    tokens = [t for t in previous if t.text in focus]
    missing = [name for name in focus if name not in {t.text for t in tokens}]
    if missing:
        request = AnalysisRequest(text=", ".join(missing), mode="deterministic")
        tokens += service.analyze(request).analysis.tokens
    return tokens


def answer_question(
    service: AnalysisService,
    question: str,
    state: DialogState,
    *,
    mentioned: Sequence[str] = (),
) -> QaAnswer:
    """`mentioned`는 라우터가 고른 성분 표기다. 질문의 낱말과 똑같이 대조한다."""
    question = service.check_text(question)
    previous = state.analysis.tokens if state.analysis else []
    tokens, unresolved = _find(service, question, previous, mentioned)
    if not tokens and not unresolved and _REFERENCE.search(question):
        tokens = _focused(service, previous, state.focus)
    notice = medical_notice(check_medical(question))
    if not tokens:
        flagged = state.analysis.flagged() if state.analysis else []
        listed = (
            f" 직전 분석에서 걸린 성분: {', '.join(t.text for t in flagged)}" if flagged else ""
        )
        return QaAnswer(
            message=UNRESOLVED if unresolved else ASK_WHICH + listed,
            ingredients=[],
            unresolved=unresolved,
            medical_notice=notice,
        )
    state.focus = [t.text for t in tokens]
    answers = [_answer(service, question, t) for t in tokens]
    evidenced = any(a.violations or a.knowledge for a in answers)
    return QaAnswer(
        message=FOUND if evidenced else NOTHING_FOUND,
        ingredients=answers,
        unresolved=unresolved,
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
        rule_note=""
        if token.check.status in _FLAGGED
        else NO_HIT_NOTE
        if token.check.status == "no_hit"
        else NOT_CHECKED_NOTE,
    )
