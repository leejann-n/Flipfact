"""루틴 안내와 통념 체크 (ADR-045). LLM을 쓰지 않는다.

출처가 있는 규칙에 해당하면 그 문구를 우리 말 요약으로 알려 줄 뿐이고, 안내가 없다는 것이 다른
주의할 점이 없다는 뜻은 아니다. 농도·날짜처럼 성분표로 알 수 없는 조건은 "해당할 수 있음"이다.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel

from flipfact.personalize.allergy import Matcher, check_allergy
from flipfact.personalize.rules_loader import (
    Myth,
    RoutineRule,
    RuleSet,
    SearchedSource,
    Side,
)
from flipfact.personalize.wardrobe import AnalyzedProduct, ProductType

Certainty = Literal["applies", "may_apply"]
# 원문이 사용 간격("직후", "1주일 사이")을 말하는 규칙. 언제 썼는지는 등록 정보로 알 수 없다
TIMING_RULE_IDS = frozenset({"deodorant_after_hair_removal", "hair_dye_perm", "bleach_perm"})


class RoutineNotice(BaseModel):
    rule_id: str
    strength: Literal["prohibit", "caution"]
    certainty: Certainty
    product_ids: list[str]
    message: str
    companion_note: str | None = None
    source_url: str
    source_title: str


class MythNotice(BaseModel):
    myth_id: str
    message: str
    product_ids: list[str]
    checked_on: date
    searched: list[SearchedSource]


class _Presence:
    """제품에 성분 묶음이 들었는가. 판정은 알레르기 판정과 같은 규칙을 쓴다(ADR-044)."""

    def __init__(self, rules: RuleSet, matcher: Matcher, same) -> None:  # type: ignore[no-untyped-def]
        self._rules, self._matcher, self._same = rules, matcher, same
        self._cache: dict[tuple[str, str], Certainty | None] = {}

    def __call__(self, product: AnalyzedProduct, group: str) -> Certainty | None:
        key = (product.product.id, group)
        if key not in self._cache:
            self._cache[key] = self._judge(product, group)
        return self._cache[key]

    def _judge(self, product: AnalyzedProduct, group: str) -> Certainty | None:
        statuses = set()
        for member in self._rules.members(group):
            result = check_allergy(member, product.tokens, self._matcher, same=self._same)
            statuses.add(result.status)
        if "found" in statuses:
            return "applies"
        return "may_apply" if "uncertain" in statuses else None


def _side(product: AnalyzedProduct, side: Side, presence: _Presence) -> Certainty | None:
    kind = product.product.product_type
    if kind in side.excluded_types:
        return None
    if kind in side.product_types:
        return "applies"
    found = {presence(product, g) for g in side.groups}
    if "applies" in found:
        # 유형을 모르면 제외 유형(씻어내는 제품 등)인지도 모른다
        unknown = side.excluded_types and kind is ProductType.OTHER
        return "may_apply" if unknown else "applies"
    return "may_apply" if "may_apply" in found else None


def _apply(
    rule: RoutineRule, products: list[AnalyzedProduct], presence: _Presence
) -> RoutineNotice | None:
    triggers = [(p, c) for p in products if (c := _side(p, rule.trigger, presence))]
    involved = triggers
    if rule.partner is not None:
        partners = [(p, c) for p in products if (c := _side(p, rule.partner, presence))]
        pairs = [
            (t, p)
            for t in triggers
            for p in partners
            if rule.same_product or t[0].product.id != p[0].product.id
        ]
        involved = [side for pair in pairs for side in pair]
    if not involved:
        return None
    unsure = (
        rule.id in TIMING_RULE_IDS
        or rule.condition_note
        or any(c == "may_apply" for _, c in involved)
    )
    return RoutineNotice(
        rule_id=rule.id,
        strength=rule.strength,
        certainty="may_apply" if unsure else "applies",
        product_ids=list(dict.fromkeys(p.product.id for p, _ in involved)),
        message=" ".join(s for s in (rule.summary, rule.condition_note) if s),
        companion_note=_companion_note(rule, products),
        source_url=str(rule.source_url),
        source_title=rule.source_title,
    )


def _companion_note(rule: RoutineRule, products: list[AnalyzedProduct]) -> str | None:
    """함께 쓰라는 제품(자외선 차단제)이 아침에 등록돼 있는지만 알린다. 안내는 없애지 않는다."""
    if not rule.companion_types:
        return None
    has = any(
        p.product.product_type in rule.companion_types and "am" in p.product.slots for p in products
    )
    return f"아침에 등록한 자외선 차단제가 {'있습니다' if has else '없습니다'}."


def check_routine(
    products: list[AnalyzedProduct], rules: RuleSet, matcher: Matcher, same
) -> list[RoutineNotice]:  # type: ignore[no-untyped-def]
    presence = _Presence(rules, matcher, same)
    return [n for rule in rules.rules if (n := _apply(rule, products, presence))]


def check_myths(
    products: list[AnalyzedProduct],
    myths: list[Myth],
    rules: RuleSet,
    matcher: Matcher,
    same,  # type: ignore[no-untyped-def]
) -> list[MythNotice]:
    presence = _Presence(rules, matcher, same)
    notices = []
    for myth in myths:
        involved: list[str] = []
        for slot in ("am", "pm"):  # 조합 통념은 같은 시간대에 둘 다 있을 때만
            used = [p for p in products if slot in p.product.slots]
            hits = [[p for p in used if presence(p, g)] for g in myth.groups]
            if all(hits):
                involved += [p.product.id for group in hits for p in group]
        if involved:
            notices.append(
                MythNotice(
                    myth_id=myth.id,
                    message=(
                        f'"{myth.claim}"는 이야기를 뒷받침하는 공식 근거를 찾지 못했습니다. '
                        "근거가 없다는 뜻은 아닙니다. 함께 쓰거나 언제 써야 하는지는 "
                        f"이 서비스가 판단하지 않습니다. (조사일 {myth.checked_on})"
                    ),
                    product_ids=list(dict.fromkeys(involved)),
                    checked_on=myth.checked_on,
                    searched=myth.searched,
                )
            )
    return notices
