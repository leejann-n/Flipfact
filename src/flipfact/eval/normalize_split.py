# ruff: noqa: E501  (한국어 설명 줄 길이)
"""정규화 평가셋을 성분표(제품) 단위로 dev/test로 나눈다.

- 같은 제품의 성분이 양쪽에 걸치지 않는다. (제품 ID를 통째로 한쪽에 배정)
- 언어와 브랜드 단위로 층화해서 6:4로 나눈다. 그래야 dev와 test에 모든 브랜드가 들어간다.
  (브랜드가 한쪽에만 있으면 그 브랜드 수치를 test로 보고하지 못한다)
- 시드를 고정하고, 분할 결과(제품 ID 목록)를 커밋한다. 한 번 나눈 뒤에는 옮기지 않는다.
- 제품 내용(성분 텍스트)은 쓰지 않는다. 분할은 ID·언어·브랜드만 본다.
"""

import csv
import random
from collections import defaultdict
from pathlib import Path

from flipfact.config import NORMALIZE_SPLIT_SEED, NORMALIZE_TEST_FRACTION
from flipfact.ingest.products import ProductRecord


def brand_of(record: ProductRecord) -> str:
    """헤더 카테고리 끝의 `, 브랜드)`에서 브랜드를 읽는다. 영문은 브랜드 없이 한 층으로 본다."""
    if record.language != "ko":
        return record.language
    return record.category.rsplit(", ", 1)[-1].rstrip(")")


def excluded_ids(review_path: Path) -> set[str]:
    with review_path.open(encoding="utf-8", newline="") as f:
        return {r["product_id"] for r in csv.DictReader(f) if r["status"] == "exclude"}


def split_products(
    records: list[ProductRecord],
    excluded: set[str],
    *,
    seed: int = NORMALIZE_SPLIT_SEED,
    test_fraction: float = NORMALIZE_TEST_FRACTION,
) -> tuple[list[str], list[str]]:
    """(dev ID 목록, test ID 목록). 층마다 test에 최소 1개, dev에 최소 1개를 둔다(층이 2개 이상일 때)."""
    strata: dict[tuple[str, str], list[str]] = defaultdict(list)
    for record in records:
        if record.product_id not in excluded:
            strata[(record.language, brand_of(record))].append(record.product_id)
    rng = random.Random(seed)
    dev: list[str] = []
    test: list[str] = []
    for key in sorted(strata):
        ids = sorted(strata[key])
        rng.shuffle(ids)
        n_test = max(1, round(test_fraction * len(ids))) if len(ids) >= 2 else 0
        test.extend(ids[:n_test])
        dev.extend(ids[n_test:])
    return sorted(dev), sorted(test)


def write_split(directory: Path, dev: list[str], test: list[str], header: str) -> None:
    for split, ids in (("dev", dev), ("test", test)):
        path = directory / split / "normalize_products.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(header + "\n" + "\n".join(ids) + "\n", encoding="utf-8", newline="\n")


def read_split(directory: Path, split: str) -> list[str]:
    path = directory / split / "normalize_products.txt"
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
