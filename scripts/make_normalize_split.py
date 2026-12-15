"""정규화 평가셋 dev/test 분할을 만든다. 한 번만 실행하고 결과(ID 목록)를 커밋한다.
이미 분할 파일이 있으면 덮어쓰지 않고 멈춘다. (test를 다시 뽑는 일을 막는다)
"""

import sys
from pathlib import Path

from flipfact.config import (
    NORMALIZE_EVAL_DIR,
    NORMALIZE_SPLIT_SEED,
    NORMALIZE_TEST_FRACTION,
    PRODUCT_REVIEW_PATH,
    PRODUCTS_RAW_DIR,
)
from flipfact.eval.normalize_split import excluded_ids, split_products, write_split
from flipfact.ingest.products import load_available_records

HEADER = (
    f"# 정규화 평가셋 분할 (성분표 단위, 언어·브랜드 층화, 시드 {NORMALIZE_SPLIT_SEED}, "
    f"test 비율 {NORMALIZE_TEST_FRACTION}). 한 번 나눈 뒤 옮기지 않는다."
)

if __name__ == "__main__":
    target = Path(NORMALIZE_EVAL_DIR) / "test" / "normalize_products.txt"
    if target.exists():
        sys.exit(f"{target}가 이미 있다. 분할은 한 번만 한다.")
    records = load_available_records(PRODUCTS_RAW_DIR)
    dev, test = split_products(records, excluded_ids(PRODUCT_REVIEW_PATH))
    write_split(NORMALIZE_EVAL_DIR, dev, test, HEADER)
    print(f"dev {len(dev)}개, test {len(test)}개")
