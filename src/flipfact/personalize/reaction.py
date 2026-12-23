"""반응 기록에서 의심 성분 후보를 추린다. 방법과 한계는 docs/REACTION_ANALYSIS.md.

트러블이 있었던 제품 여럿에 공통이고 괜찮았던 제품에는 없는 성분을 개수로 보여 줄 뿐이다.
표본이 작아 유의성 검정은 하지 않으며, 원인이라고 말하지 않는다.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from flipfact import config
from flipfact.personalize.wardrobe import AnalyzedProduct

Same = Callable[[str, str], bool]


class Candidate(BaseModel):
    ingredient_id: str
    name: str
    trouble_count: int
    trouble_total: int


class ReactionResult(BaseModel):
    status: Literal["ok", "need_more_trouble", "need_ok", "none_found"]
    candidates: list[Candidate] = []
    unidentified_count: int = 0  # 확실히 식별하지 못해 비교에서 뺀 성분 수


def find_suspects(products: list[AnalyzedProduct], same: Same) -> ReactionResult:
    trouble = _distinct(p for p in products if p.product.reaction == "trouble")
    fine = _distinct(p for p in products if p.product.reaction == "ok")
    unidentified = sum(
        1
        for p in trouble + fine
        for t in p.tokens
        if t.match.ingredient_id is None or t.match.is_uncertain
    )
    if len(trouble) < config.REACTION_MIN_TROUBLE:
        return ReactionResult(status="need_more_trouble", unidentified_count=unidentified)
    if not fine:
        return ReactionResult(status="need_ok", unidentified_count=unidentified)
    # 괜찮았던 제품은 불확실 후보까지 "있을 수 있음"으로 본다
    in_fine = [
        i
        for p in fine
        for t in p.tokens
        if t.match.ingredient_id is not None
        for i in (t.match.ingredient_id, *t.match.alternative_ids)
    ]
    found: list[Candidate] = []
    for ingredient_id, name in _identified(trouble, same):
        count = sum(1 for p in trouble if _has(p, ingredient_id, same))
        if count >= config.REACTION_MIN_TROUBLE and not any(
            same(ingredient_id, other) for other in in_fine
        ):
            found.append(
                Candidate(
                    ingredient_id=ingredient_id,
                    name=name,
                    trouble_count=count,
                    trouble_total=len(trouble),
                )
            )
    found.sort(key=lambda c: (-c.trouble_count, c.name))
    return ReactionResult(
        status="ok" if found else "none_found",
        candidates=found,
        unidentified_count=unidentified,
    )


def _distinct(products) -> list[AnalyzedProduct]:  # type: ignore[no-untyped-def]
    """성분 목록이 같은 제품은 하나로 센다(같은 제품을 두 번 등록한 경우)."""
    unique = {frozenset(t.text for t in p.tokens): p for p in products}
    return list(unique.values())


def _confirmed(product: AnalyzedProduct) -> list[tuple[str, str]]:
    return [
        (t.match.ingredient_id, t.text)
        for t in product.tokens
        if t.match.ingredient_id is not None and not t.match.is_uncertain
    ]


def _identified(products: list[AnalyzedProduct], same: Same) -> list[tuple[str, str]]:
    """확실히 식별된 성분을 같은 성분끼리 하나로 모은다."""
    unique: list[tuple[str, str]] = []
    for product in products:
        for ingredient_id, name in _confirmed(product):
            if not any(same(ingredient_id, seen) for seen, _ in unique):
                unique.append((ingredient_id, name))
    return unique


def _has(product: AnalyzedProduct, ingredient_id: str, same: Same) -> bool:
    return any(same(ingredient_id, other) for other, _ in _confirmed(product))
