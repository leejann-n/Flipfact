"""검색 평가셋 (K8). 질문 하나는 (성분, 섹션)의 지식을 찾는 것이다.

만드는 순서(결과를 보기 전에 고정한다):
1. 지식 chunk가 있는 성분을 **성분 단위로** dev:test = 6:4로 나눈다(시드 고정). 같은 성분의 질문이
   양쪽에 섞이지 않는다. 분할을 먼저 동결한다.
2. 각 분할에서 (성분, 섹션) 쌍을 시드로 뽑아 dev 30건, test 20건을 만든다.
3. 질문은 섹션별 말바꿈 틀에서 고른다. 사람이 쓴 자연스러운 질문이 아니라 **틀로 만든 질문**이고
   사람이 확인한 것도 아니다. 질문에 성분명이 들어 있어 검색이 쉽게 나올 수 있다(한계).
정답(`gold_claim_ids`)은 그 성분·섹션의 claim id 전부다. 검색 결과를 보고 정하지 않는다.
"""

import json
import random
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from flipfact.config import (
    RETRIEVAL_DEV_FRACTION,
    RETRIEVAL_EVAL_SEED,
    RETRIEVAL_GOLD_FILE,
    RETRIEVAL_GOLD_SIZE,
)
from flipfact.rag.knowledge import KnowledgeDoc

PARAPHRASES: dict[str, tuple[str, ...]] = {
    "definition": (
        "{name}은 어떤 원료인가요?",
        "{name}의 기원과 정의가 궁금해요",
        "{name}은 무엇에서 얻은 성분인가요?",
    ),
    "regulation": (
        "{name}의 사용 한도는 얼마인가요?",
        "{name}은 화장품에 얼마까지 넣을 수 있나요?",
        "고시에서 {name}의 사용기준은 어떻게 정하나요?",
    ),
    "caution": (
        "{name}을 쓸 때 주의할 점은 무엇인가요?",
        "{name}을 쓰면 안 되는 경우가 있나요?",
        "{name}에 붙은 조건이나 예외가 있나요?",
    ),
}


class GoldItem(BaseModel):
    item_id: str
    split: str
    ingredient_id: str
    section: str
    query: str
    gold_claim_ids: list[str]


def split_ingredients(
    ingredient_ids: Sequence[str],
    *,
    seed: int = RETRIEVAL_EVAL_SEED,
    dev_fraction: float = RETRIEVAL_DEV_FRACTION,
) -> dict[str, list[str]]:
    ids = sorted(set(ingredient_ids))
    random.Random(seed).shuffle(ids)
    cut = round(len(ids) * dev_fraction)
    return {"dev": sorted(ids[:cut]), "test": sorted(ids[cut:])}


def build_gold(
    docs: Sequence[KnowledgeDoc],
    *,
    seed: int = RETRIEVAL_EVAL_SEED,
    size: int = RETRIEVAL_GOLD_SIZE,
    dev_fraction: float = RETRIEVAL_DEV_FRACTION,
) -> list[GoldItem]:
    by_id = {d.ingredient_id: d for d in docs}
    with_chunks = [d.ingredient_id for d in docs if d.claims]
    split = split_ingredients(with_chunks, seed=seed, dev_fraction=dev_fraction)
    wanted = {"dev": round(size * dev_fraction), "test": size - round(size * dev_fraction)}
    items: list[GoldItem] = []
    for name, ingredients in split.items():
        pairs = sorted(
            (i, s) for i in ingredients for s in PARAPHRASES if by_id[i].section_claims(s)
        )
        rng = random.Random(f"{seed}-{name}")
        chosen = rng.sample(pairs, min(wanted[name], len(pairs)))
        for number, (ingredient_id, section) in enumerate(sorted(chosen)):
            doc = by_id[ingredient_id]
            templates = PARAPHRASES[section]
            query = templates[rng.randrange(len(templates))].format(name=doc.name_ko)
            items.append(
                GoldItem(
                    item_id=f"{name}-{number:03d}",
                    split=name,
                    ingredient_id=ingredient_id,
                    section=section,
                    query=query,
                    gold_claim_ids=[c.claim_id for c in doc.section_claims(section)],
                )
            )
    return items


def write_gold(items: Sequence[GoldItem], directory: Path) -> None:
    for split in ("dev", "test"):
        path = directory / split / RETRIEVAL_GOLD_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [i.model_dump_json() for i in items if i.split == split]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def load_gold(directory: Path, split: str) -> list[GoldItem]:
    path = directory / split / RETRIEVAL_GOLD_FILE
    return [GoldItem(**json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines()]
