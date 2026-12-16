"""rules 평가셋 (b)의 제품 30개를 고른다 (dev 18, test 12). 성분 내용은 보지 않는다. (ADR-014)

실행: uv run python scripts/make_rules_product_list.py
"""

from pathlib import Path

from flipfact.config import NORMALIZE_EVAL_DIR, PRODUCTS_RAW_DIR
from flipfact.eval.normalize_split import read_split
from flipfact.eval.rules_products import select_products, write_product_list
from flipfact.ingest.products import load_available_records


def main() -> None:
    records = {r.product_id: r.language for r in load_available_records(Path(PRODUCTS_RAW_DIR))}
    splits = {s: read_split(Path(NORMALIZE_EVAL_DIR), s) for s in ("dev", "test")}
    chosen = select_products(splits, records)
    write_product_list(Path(NORMALIZE_EVAL_DIR), chosen)
    for split, ids in chosen.items():
        print(f"{split}: {len(ids)}개 {ids}")


if __name__ == "__main__":
    main()
