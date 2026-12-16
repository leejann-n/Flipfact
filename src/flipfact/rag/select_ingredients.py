"""지식 문서를 쓸 성분(최대 50개)을 고른다. (Phase 03 K2)

고르는 규칙은 결과를 보기 전에 정해 두었고, **dev 제품만** 읽는다(test 제품의 빈도는 쓰지 않는다).
- `frequent`: dev 제품 몇 개에 나오는지(확실히 정규화된 토큰만) 상위. 최소 제품 수 이상.
- `annex2`: 별표 2(사용상 제한) 항목에 이름이 닿는 성분 중 dev 빈도 순(빈도가 같으면 id 순).
두 경우 모두 **공식 출처로 쓸 근거가 있어야** 뽑는다: 별표 항목에 닿거나, 정의에
`다음의 구조를 갖는`만 있는 일반 문구가 아닌 구체적인 정의가 있어야 한다.
같은 성분은 한 번만 넣고 먼저 해당된 규칙을 기록한다.
"""

import csv
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from pydantic import BaseModel

from flipfact.config import (
    GENERIC_DEFINITION_CUE,
    KNOWLEDGE_FREQUENT_COUNT,
    KNOWLEDGE_MAX_INGREDIENTS,
    KNOWLEDGE_MIN_DEV_PRODUCTS,
)

SELECTION_COLUMNS = [
    "ingredient_id",
    "name_ko",
    "selection",
    "dev_product_count",
    "annex_rule_ids",
    "has_specific_definition",
]


class Selected(BaseModel):
    ingredient_id: str
    name_ko: str
    selection: str  # frequent | annex2
    dev_product_count: int
    annex_rule_ids: list[str]
    has_specific_definition: bool


def has_specific_definition(definition: str | None) -> bool:
    return bool(definition and definition.strip() and GENERIC_DEFINITION_CUE not in definition)


def count_dev_products(ids_by_product: Mapping[str, Iterable[str]]) -> Counter[str]:
    """성분 id별로 나온 제품 수. 한 제품에 같은 성분이 여러 번 나와도 한 번만 센다."""
    counts: Counter[str] = Counter()
    for ids in ids_by_product.values():
        counts.update(set(ids))
    return counts


def select_ingredients(
    counts: Mapping[str, int],
    names: Mapping[str, str],
    definitions: Mapping[str, str | None],
    annex_rules: Mapping[str, Sequence[str]],
    annex2_ids: set[str],
    *,
    frequent_count: int = KNOWLEDGE_FREQUENT_COUNT,
    max_total: int = KNOWLEDGE_MAX_INGREDIENTS,
    min_products: int = KNOWLEDGE_MIN_DEV_PRODUCTS,
) -> list[Selected]:
    """`annex_rules`: 성분 id -> 닿는 별표 규정 id. `annex2_ids`: 그중 별표 2에 닿는 성분."""

    def sourced(ingredient_id: str) -> bool:
        return bool(annex_rules.get(ingredient_id)) or has_specific_definition(
            definitions.get(ingredient_id)
        )

    def entry(ingredient_id: str, selection: str) -> Selected:
        return Selected(
            ingredient_id=ingredient_id,
            name_ko=names[ingredient_id],
            selection=selection,
            dev_product_count=counts.get(ingredient_id, 0),
            annex_rule_ids=list(annex_rules.get(ingredient_id, ())),
            has_specific_definition=has_specific_definition(definitions.get(ingredient_id)),
        )

    ranked = sorted(counts, key=lambda i: (-counts[i], i))
    chosen: list[Selected] = []
    taken: set[str] = set()
    for ingredient_id in ranked:
        if len(chosen) >= frequent_count or counts[ingredient_id] < min_products:
            break
        if sourced(ingredient_id):
            chosen.append(entry(ingredient_id, "frequent"))
            taken.add(ingredient_id)
    annex_pool = sorted(annex2_ids, key=lambda i: (-counts.get(i, 0), i))
    for ingredient_id in annex_pool:
        if len(chosen) >= max_total:
            break
        if ingredient_id not in taken and sourced(ingredient_id):
            chosen.append(entry(ingredient_id, "annex2"))
            taken.add(ingredient_id)
    return chosen


def write_selection(path: Path, selected: Sequence[Selected]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SELECTION_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for item in selected:
            writer.writerow(
                {
                    **item.model_dump(),
                    "annex_rule_ids": ";".join(item.annex_rule_ids),
                    "has_specific_definition": str(item.has_specific_definition).lower(),
                }
            )
