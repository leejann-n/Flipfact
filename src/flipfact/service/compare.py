"""성분표 두 개를 비교한다. 제품 DB 없이 사용자가 넣은 두 성분표만 본다 (ADR-048).

판정은 기존 분석 서비스의 결정적 모드(LLM 없음)가 한다. 여기서는 두 결과의 집합 연산만 한다.
성분을 확실히 식별하지 못한 이름은 "한쪽에만 있다"고 하지 않고 비교하지 못했다고 따로 낸다.
"""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel

from flipfact.agent.models import DISCLAIMER, AnalysisReport
from flipfact.regulation.models import Violation
from flipfact.service.analysis import (
    ALLERGY_SCOPE_NOTE,
    PREGNANCY_NOTE,
    AnalysisService,
    allergy_items,
)
from flipfact.service.models import AllergyItem, AnalysisRequest, Profile

NOT_COMPARED_NOTE = (
    "성분을 확실히 식별하지 못한 이름이 있습니다. 그 성분이 상대 제품에도 있는지는 알 수 없어서 "
    "'한쪽에만 있는 성분'에 넣지 않았고, 상대 쪽 목록에 다른 이름으로 들어 있을 수 있습니다."
)


class ComparedIngredient(BaseModel):
    ingredient_id: str
    name: str  # 성분표에 적힌 표기


class FlaggedIngredient(BaseModel):
    name: str
    status: str  # confirmed / conditional / possible
    violations: list[Violation]


class CompareResult(BaseModel):
    common: list[ComparedIngredient]
    only_a: list[ComparedIngredient]
    only_b: list[ComparedIngredient]
    uncompared_a: list[str]
    uncompared_b: list[str]
    flagged_a: list[FlaggedIngredient]
    flagged_b: list[FlaggedIngredient]
    allergies_a: list[AllergyItem]
    allergies_b: list[AllergyItem]
    notes: list[str]
    medical_notice: str | None
    disclaimer: str = DISCLAIMER


def _identified(report: AnalysisReport) -> dict[str, ComparedIngredient]:
    found: dict[str, ComparedIngredient] = {}
    for token in report.analysis.tokens:
        ingredient_id = token.match.ingredient_id
        if ingredient_id and not token.match.is_uncertain:
            found.setdefault(
                ingredient_id, ComparedIngredient(ingredient_id=ingredient_id, name=token.text)
            )
    return found


def _uncompared(report: AnalysisReport) -> list[str]:
    return [
        t.text for t in report.analysis.tokens if not t.match.ingredient_id or t.match.is_uncertain
    ]


def _flagged(report: AnalysisReport) -> list[FlaggedIngredient]:
    return [
        FlaggedIngredient(name=t.text, status=t.check.status, violations=t.check.violations)
        for t in report.analysis.flagged()
    ]


class CompareService:
    """화면과 API가 쓰는 비교 입구. LLM을 부르지 않는다."""

    def __init__(self, service: AnalysisService) -> None:
        self._service = service

    def compare(self, text_a: str, text_b: str, profile: Profile | None = None) -> CompareResult:
        return compare_labels(self._service, text_a, text_b, profile=profile)


def compare_labels(
    service: AnalysisService,
    text_a: str,
    text_b: str,
    *,
    profile: Profile | None = None,
    question: str | None = None,
) -> CompareResult:
    profile = profile or Profile()
    report_a, report_b = (
        service.analyze(
            AnalysisRequest(text=text, question=question, profile=profile, mode="deterministic")
        )
        for text in (text_a, text_b)
    )
    same: Callable[[str, str], bool] = service.same_ingredient or (lambda x, y: x == y)
    a, b = _identified(report_a), _identified(report_b)
    in_b = {i for i in a if any(same(i, j) for j in b)}
    in_a = {j for j in b if any(same(i, j) for i in a)}
    uncompared_a, uncompared_b = _uncompared(report_a), _uncompared(report_b)

    notes = [PREGNANCY_NOTE] if profile.pregnant_or_nursing else []
    if profile.allergies:
        notes.append(ALLERGY_SCOPE_NOTE)
    if uncompared_a or uncompared_b:
        notes.append(NOT_COMPARED_NOTE)
    allergies_a, allergies_b = (
        allergy_items(
            profile.allergies, r.analysis.tokens, service.normalizer, service.same_ingredient
        )
        for r in (report_a, report_b)
    )
    return CompareResult(
        common=[item for i, item in a.items() if i in in_b],
        only_a=[item for i, item in a.items() if i not in in_b],
        only_b=[item for j, item in b.items() if j not in in_a],
        uncompared_a=uncompared_a,
        uncompared_b=uncompared_b,
        flagged_a=_flagged(report_a),
        flagged_b=_flagged(report_b),
        allergies_a=allergies_a,
        allergies_b=allergies_b,
        notes=notes,
        medical_notice=report_a.medical_notice,
    )
