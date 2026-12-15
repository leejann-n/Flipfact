# ruff: noqa: E501  (한국어 설명 줄 길이)
"""정규화 정답 라벨. 라벨 파일에는 성분 원문을 넣지 않는다.

브랜드 공식몰 원문은 저장소에 두지 않는 원칙이라, 라벨은 (제품 ID, 토큰 순번, 토큰 해시)로 가리킨다.
원문과 파서가 있으면 같은 토큰을 다시 만들 수 있고, 해시가 다르면(파서가 바뀌었거나 원문이 달라졌으면)
`verify_labels`가 알려준다.
"""

import csv
import hashlib
from collections.abc import Iterable
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from flipfact.normalize.parser import IngredientToken

INGREDIENT = "ingredient"  # 마스터의 성분 (ingredient_ids에 허용되는 ID들)
NOT_IN_MASTER = "not_in_master"  # 실제 성분이지만 마스터에 없다 (정답은 '매칭 없음')
PARSE_ERROR = (
    "parse_error"  # 파서가 토큰을 성분 하나로 자르지 못했다 (정규화 정확도에서 제외, 따로 센다)
)
NOT_AN_INGREDIENT = "not_an_ingredient"  # 성분이 아닌 문구(마케팅 표기 등)
KINDS = {INGREDIENT, NOT_IN_MASTER, PARSE_ERROR, NOT_AN_INGREDIENT}

TIER_A = "A"  # 이름이 마스터 표준명과 같다 (키 일치, 유일)
TIER_B = "B"  # 별칭·영문 INCI로 일치 (유일)
TIER_C = "C"  # 후보를 사람이 판단했거나 애매하다 (확인 필요)

FIELDS = [
    "split",
    "product_id",
    "token_index",
    "token_sha8",
    "kind",
    "ingredient_ids",
    "source",
    "tier",
    "needs_review",
    "checked",
    "note",
]


class GoldLabel(BaseModel):
    model_config = ConfigDict(frozen=True)

    split: str
    product_id: str
    token_index: int
    token_sha8: str
    kind: str
    ingredient_ids: tuple[str, ...] = ()
    source: str  # auto_exact | llm_candidate
    tier: str
    needs_review: bool
    checked: str = ""  # 사람이 확인하면 'human'
    note: str = ""


def token_sha8(token: IngredientToken) -> str:
    return hashlib.sha256(token.text.encode("utf-8")).hexdigest()[:8]


def write_labels(path: Path, labels: Iterable[GoldLabel]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for label in labels:
            row = label.model_dump()
            row["ingredient_ids"] = "|".join(label.ingredient_ids)
            row["needs_review"] = int(label.needs_review)
            writer.writerow(row)


def read_labels(path: Path) -> list[GoldLabel]:
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    labels = []
    for row in rows:
        if row["kind"] not in KINDS:
            raise ValueError(f"알 수 없는 kind: {row['kind']!r} ({row['product_id']})")
        ids = tuple(i for i in row["ingredient_ids"].split("|") if i)
        if (row["kind"] == INGREDIENT) != bool(ids):
            raise ValueError(
                f"kind와 ingredient_ids가 맞지 않다: {row['product_id']} {row['token_index']}"
            )
        labels.append(
            GoldLabel(
                split=row["split"],
                product_id=row["product_id"],
                token_index=int(row["token_index"]),
                token_sha8=row["token_sha8"],
                kind=row["kind"],
                ingredient_ids=ids,
                source=row["source"],
                tier=row["tier"],
                needs_review=bool(int(row["needs_review"])),
                checked=row["checked"],
                note=row["note"],
            )
        )
    return labels


def verify_labels(
    labels: Iterable[GoldLabel], tokens_by_product: dict[str, list[IngredientToken]]
) -> list[str]:
    """라벨이 가리키는 토큰이 지금 파서 결과와 같은지 본다. 어긋나는 항목을 문자열로 돌려준다."""
    problems = []
    for label in labels:
        tokens = tokens_by_product.get(label.product_id)
        if tokens is None:
            problems.append(f"missing_product:{label.product_id}")
        elif (
            label.token_index >= len(tokens)
            or token_sha8(tokens[label.token_index]) != label.token_sha8
        ):
            problems.append(f"mismatch:{label.product_id}:{label.token_index}")
    return problems
