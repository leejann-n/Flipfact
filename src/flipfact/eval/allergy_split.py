# ruff: noqa: E501  (한국어 설명 줄 길이)
"""알레르기 평가셋의 입력 성분 풀과 dev/test 분할 (ADR-044 결정 9).

- 풀: 실제 제품 성분표 라벨(`normalize_labels.csv`)에 성분으로 나온 마스터 레코드. 흔한 화장품 성분이 된다.
  풀을 고르는 데 정규화 매처의 결과는 쓰지 않는다(라벨은 매처와 별도로 만들었다).
- 제외: 같은 이름을 쓰는 다른 레코드가 있는 성분(`ambiguous`, 사람이 판단 → needs_human)과
  군 이름("향료" 등, 범위 밖 `group_name`).
- 성분(ingredient_id) 단위로 나눠서 같은 성분의 변형이 양쪽에 걸치지 않는다.
- 분할 파일은 라벨링·실행 전에 커밋한다. 한 번 나눈 뒤에는 옮기지 않는다.
"""

import csv
import json
from collections.abc import Iterable, Mapping
from pathlib import Path

from pydantic import BaseModel

from flipfact.config import (
    ALLERGY_GROUP_NAMES,
    ALLERGY_SPLIT_SEED,
    ALLERGY_TEST_FRACTION,
    DB_PATH,
)
from flipfact.eval.allergy_master import AllergyMaster, split_ids

LABELS_PATH = Path("data/eval/normalize_labels.csv")
SPLIT_PATH = Path("data/eval/allergy_split.json")


class AllergySplit(BaseModel):
    seed: int
    test_fraction: float
    dev: list[str]
    test: list[str]
    excluded: dict[str, str]  # ingredient_id → ambiguous | group_name


def build_split(
    label_rows: Iterable[Mapping[str, str]],
    master: AllergyMaster,
    *,
    seed: int = ALLERGY_SPLIT_SEED,
    test_fraction: float = ALLERGY_TEST_FRACTION,
    group_names: tuple[str, ...] = ALLERGY_GROUP_NAMES,
) -> AllergySplit:
    pool = sorted(
        {
            row["ingredient_ids"]
            for row in label_rows
            if row["kind"] == "ingredient" and row["ingredient_ids"] in master
        }
    )
    excluded: dict[str, str] = {}
    for ingredient_id in pool:
        if master.name_ko(ingredient_id) in group_names:
            excluded[ingredient_id] = "group_name"
        elif master.ambiguous_with(ingredient_id):
            excluded[ingredient_id] = "ambiguous"
    usable = [i for i in pool if i not in excluded]
    dev, test = split_ids(usable, seed=seed, test_fraction=test_fraction)
    return AllergySplit(
        seed=seed, test_fraction=test_fraction, dev=dev, test=test, excluded=excluded
    )


def write_split(path: Path, split: AllergySplit) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(split.model_dump(), ensure_ascii=False, indent=2, sort_keys=True)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def read_split(path: Path = SPLIT_PATH) -> AllergySplit:
    return AllergySplit.model_validate_json(path.read_text(encoding="utf-8"))


def main() -> None:
    with LABELS_PATH.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    split = build_split(rows, AllergyMaster(DB_PATH))
    write_split(SPLIT_PATH, split)
    print(f"dev {len(split.dev)}, test {len(split.test)}, 제외 {len(split.excluded)}")


if __name__ == "__main__":
    main()
