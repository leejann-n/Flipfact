"""화장대 검사: 성분 이름을 정규화한 뒤 루틴 안내·통념 체크·반응 기록·프로필 안내를 묶는다.

API와 UI가 같은 서비스를 쓴다. LLM을 부르지 않고, 받은 내용을 저장하거나 로그에 남기지 않는다.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from pydantic import BaseModel

from flipfact import config
from flipfact.analyze import Normalizer
from flipfact.normalize.models import MatchResult
from flipfact.normalize.parser import parse_ingredients
from flipfact.personalize.allergy import check_allergy
from flipfact.personalize.reaction import ReactionResult, find_suspects
from flipfact.personalize.routine_checker import (
    MythNotice,
    RoutineNotice,
    check_myths,
    check_routine,
)
from flipfact.personalize.rules_loader import Myth, RuleSet, load_myths, load_rules
from flipfact.personalize.wardrobe import AnalyzedProduct, Token, Wardrobe
from flipfact.service.analysis import ALLERGY_SCOPE_NOTE, PREGNANCY_NOTE, allergy_items
from flipfact.service.models import AllergyItem, InvalidRequestError

# 화면에 항상 보인다 (사용자 검수 2026-12-23)
ROUTINE_SCOPE_NOTE = (
    "안내 범위: 시트릭애씨드는 pH 조절용으로 흔히 쓰여 AHA 안내 대상에서 제외했습니다. "
    "레티놀은 ‘레티놀’만, 비타민C는 ‘아스코빅애씨드’만 봅니다. 유도체(레티닐팔미테이트, "
    "아스코빌글루코사이드 등)와 만델릭애씨드에는 안내가 뜨지 않습니다."
)


class WardrobeReport(BaseModel):
    routine: list[RoutineNotice]
    myths: list[MythNotice]
    reaction: ReactionResult
    rule_count: int
    unidentified: dict[str, int]  # 제품 id → 확실히 확인하지 못한 항목 수 (0은 뺀다)
    profile_notes: list[str]
    allergies: list[AllergyItem] = []  # 화장대 전체 성분에 대한 판정 상태


class _Memo:
    """검사 한 번 동안만 같은 이름의 정규화를 다시 하지 않는다."""

    def __init__(self, inner: Normalizer) -> None:
        self._inner = inner
        self._seen: dict[tuple[str, tuple[str, ...]], MatchResult] = {}

    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        key = (raw, alternatives)
        if key not in self._seen:
            self._seen[key] = self._inner.match(raw, alternatives)
        return self._seen[key]


class WardrobeService:
    def __init__(
        self,
        normalizer: Normalizer,
        same: Callable[[str, str], bool],
        rules: RuleSet,
        myths: list[Myth],
    ) -> None:
        self._normalizer, self._same = normalizer, same
        self._rules, self._myths = rules, myths
        # 런타임당 서비스가 하나라 API·화면의 모든 요청이 이 잠금을 함께 쓴다
        self._slot = threading.Lock()

    def check(self, wardrobe: Wardrobe) -> WardrobeReport:
        """상한을 넘거나 다른 검사가 끝나지 않으면 `InvalidRequestError`."""
        if (
            sum(len(p.ingredients) for p in wardrobe.products)
            > config.WARDROBE_MAX_TOTAL_INGREDIENTS
        ):
            raise InvalidRequestError(
                "wardrobe_too_large",
                f"화장대의 성분이 모두 합쳐 {config.WARDROBE_MAX_TOTAL_INGREDIENTS:,}개를 넘어 "
                "검사하지 않았습니다. 제품을 빼 주세요.",
            )
        if not self._slot.acquire(timeout=config.WARDROBE_CHECK_WAIT_S):
            raise InvalidRequestError(
                "wardrobe_busy", "다른 검사를 처리하고 있습니다. 잠시 뒤 다시 시도해 주세요."
            )
        try:
            return self._check(wardrobe)
        finally:
            self._slot.release()

    def _check(self, wardrobe: Wardrobe) -> WardrobeReport:
        matcher = _Memo(self._normalizer)
        products = [
            AnalyzedProduct(p, [_token(name, matcher) for name in p.ingredients])
            for p in wardrobe.products
        ]
        unidentified = {
            p.product.id: count
            for p in products
            if (count := sum(1 for t in p.tokens if _unconfirmed(t.match)))
        }
        names = [a for a in wardrobe.profile.allergies if a.strip()]
        tokens = [t for p in products for t in p.tokens]
        allergies = allergy_items(names, tokens, matcher, self._same) if products else []
        return WardrobeReport(
            routine=check_routine(products, self._rules, matcher, self._same),
            myths=check_myths(products, self._myths, self._rules, matcher, self._same),
            reaction=find_suspects(products, self._same),
            rule_count=len(self._rules.rules),
            unidentified=unidentified,
            profile_notes=self._profile_notes(wardrobe, products, matcher, allergies),
            allergies=allergies,
        )

    def _profile_notes(
        self,
        wardrobe: Wardrobe,
        products: list[AnalyzedProduct],
        matcher: _Memo,
        allergies: list[AllergyItem],
    ) -> list[str]:
        notes = [PREGNANCY_NOTE] if wardrobe.profile.pregnant_or_nursing else []
        if not allergies:
            return notes
        notes.append(ALLERGY_SCOPE_NOTE)
        for item in allergies:
            hits = [
                p.product.name
                for p in products
                if check_allergy(item.allergy, p.tokens, matcher, same=self._same).status
                in ("found", "uncertain")
            ]
            notes.append(f"{item.message} (제품: {', '.join(hits)})" if hits else item.message)
        return notes


def _unconfirmed(match: MatchResult) -> bool:
    """못 찾았거나 불확실한 매칭. 반응 기록이 식별하지 못한 것으로 세는 기준과 같다."""
    return match.ingredient_id is None or match.is_uncertain


def _token(name: str, matcher: _Memo) -> Token:
    """저장한 이름 하나를 다시 정규화한다. 괄호 병기는 파서가 대안 이름으로 뽑는다."""
    parsed = parse_ingredients(name)
    if len(parsed) == 1:
        return Token(parsed[0].text, matcher.match(parsed[0].text, parsed[0].alternatives))
    return Token(name, matcher.match(name))


def build_wardrobe_service(
    normalizer: Normalizer, same: Callable[[str, str], bool]
) -> WardrobeService:
    """규칙 파일을 읽어 서비스를 만든다. 파일이 규칙을 어기면 시작하지 않는다."""
    rules = load_rules(config.ROUTINE_RULES_PATH)
    myths = load_myths(config.MYTH_CHECKS_PATH, {g.id for g in rules.groups})
    return WardrobeService(normalizer, same, rules, myths)
