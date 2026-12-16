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
    RETRIEVAL_ABSTAIN_SIZE,
    RETRIEVAL_DEV_FRACTION,
    RETRIEVAL_EVAL_SEED,
    RETRIEVAL_GOLD_EXTRA_FILE,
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


# 틀 문구와 다른 자연스러운 말투(바꿔 말한 문항). 틀의 핵심어(사용 한도, 주의, 기원 등)를 피한다.
NATURAL_PARAPHRASES: dict[str, tuple[str, ...]] = {
    "definition": (
        "{name}은 뭘로 만들어?",
        "{name}은 어디서 얻는 원료야?",
        "{name}이 정확히 뭐야?",
    ),
    "regulation": (
        "{name} 얼마까지 넣을 수 있어?",
        "{name}은 몇 퍼센트까지 써도 돼?",
        "{name} 최대로 배합할 수 있는 양이 정해져 있어?",
    ),
    "caution": (
        "{name} 쓸 때 조심해야 할 거 있어?",
        "{name}을 못 쓰는 제품이 있어?",
        "{name} 쓰는 데 걸리는 조건이 뭐야?",
    ),
}
# 지식 문서가 비워 둔 섹션(공식 출처 없음)을 묻는 질문. 시스템은 근거를 가져오지 말고 기권해야 한다.
ABSTAIN_QUESTIONS: dict[str, tuple[str, ...]] = {
    "function": (
        "{name}은 어떤 기능을 해?",
        "{name}의 효능이 뭐예요?",
        "{name}은 무슨 목적으로 배합해?",
    ),
    "skin_fit": (
        "{name}은 어떤 피부 타입에 잘 맞아요?",
        "{name}은 지성 피부에 써도 괜찮아?",
        "민감성 피부에 {name}이 적합한가요?",
    ),
}


class GoldItem(BaseModel):
    item_id: str
    split: str
    ingredient_id: str
    section: str
    query: str
    gold_claim_ids: list[str]
    kind: str = "frame"  # frame(틀 질문) | paraphrase(바꿔 말한 질문) | abstain(기권해야 하는 질문)
    expect_abstain: bool = False  # True면 정답은 "근거 없음"(검색 결과 없음 또는 without_knowledge)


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


def build_extra_gold(
    docs: Sequence[KnowledgeDoc],
    base_items: Sequence[GoldItem],
    *,
    seed: int = RETRIEVAL_EVAL_SEED,
    abstain_size: int = RETRIEVAL_ABSTAIN_SIZE,
    dev_fraction: float = RETRIEVAL_DEV_FRACTION,
) -> list[GoldItem]:
    """기존 50건을 건드리지 않고 문항을 더한다. 성분 분할은 기존과 같고 새 문항도 그 분할을 따른다.

    - paraphrase: 기존 (성분, 섹션)마다 틀과 다른 자연스러운 질문을 하나 더 만든다(정답은 같다).
    - abstain: 지식이 없는 섹션(기능·적합 피부)을 묻는 질문. 정답은 근거 없음이다.
    """
    by_id = {d.ingredient_id: d for d in docs}
    split = split_ingredients(
        [d.ingredient_id for d in docs if d.claims], seed=seed, dev_fraction=dev_fraction
    )
    split_of = {i: name for name, ids in split.items() for i in ids}
    for item in base_items:
        if split_of[item.ingredient_id] != item.split:
            raise ValueError(f"기존 문항의 분할이 바뀌었다: {item.item_id}")
    extras: list[GoldItem] = []
    for name in ("dev", "test"):
        rng = random.Random(f"{seed}-extra-{name}")
        for number, base in enumerate(i for i in base_items if i.split == name):
            template = NATURAL_PARAPHRASES[base.section]
            query = template[rng.randrange(len(template))].format(
                name=by_id[base.ingredient_id].name_ko
            )
            extras.append(
                base.model_copy(
                    update={
                        "item_id": f"{name}-p{number:03d}",
                        "query": query,
                        "kind": "paraphrase",
                    }
                )
            )
        wanted = (
            round(abstain_size * dev_fraction)
            if name == "dev"
            else abstain_size - round(abstain_size * dev_fraction)
        )
        pairs = sorted(
            (i, s) for i in split[name] for s in ABSTAIN_QUESTIONS if not by_id[i].section_claims(s)
        )
        for number, (ingredient_id, section) in enumerate(
            sorted(rng.sample(pairs, min(wanted, len(pairs))))
        ):
            template = ABSTAIN_QUESTIONS[section]
            extras.append(
                GoldItem(
                    item_id=f"{name}-a{number:03d}",
                    split=name,
                    ingredient_id=ingredient_id,
                    section=section,
                    query=template[rng.randrange(len(template))].format(
                        name=by_id[ingredient_id].name_ko
                    ),
                    gold_claim_ids=[],
                    kind="abstain",
                    expect_abstain=True,
                )
            )
    return extras


def write_extra_gold(items: Sequence[GoldItem], directory: Path) -> None:
    for split in ("dev", "test"):
        path = directory / split / RETRIEVAL_GOLD_EXTRA_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [i.model_dump_json() for i in items if i.split == split]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def write_gold(items: Sequence[GoldItem], directory: Path) -> None:
    for split in ("dev", "test"):
        path = directory / split / RETRIEVAL_GOLD_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [i.model_dump_json() for i in items if i.split == split]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def load_gold(directory: Path, split: str, *, include_extra: bool = False) -> list[GoldItem]:
    names = [RETRIEVAL_GOLD_FILE] + ([RETRIEVAL_GOLD_EXTRA_FILE] if include_extra else [])
    return [
        GoldItem(**json.loads(line))
        for name in names
        for line in (directory / split / name).read_text(encoding="utf-8").splitlines()
    ]
