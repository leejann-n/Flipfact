"""rules 평가셋 (b): 제품 토큰을 규제정보 API와 대조해 후보를 뽑고 확인용 시트를 만든다. (ADR-014)

시트는 원문이 들어 있어 `data/eval/local/`(gitignore)에만 쓴다. checker는 실행하지 않는다.
실행: uv run python scripts/make_rules_product_sheet.py
"""

from pathlib import Path

from flipfact.config import DB_PATH, NORMALIZE_EVAL_DIR, PRODUCTS_RAW_DIR, RULES_PRODUCT_SHEET_DIR
from flipfact.eval.regulation_xcheck import load_inputs
from flipfact.eval.rules_products import CandidateFinder, read_product_list, write_sheet
from flipfact.ingest.products import load_available_records
from flipfact.normalize.parser import parse_ingredients


def main() -> None:
    rules, apis = load_inputs(Path(DB_PATH))
    finder = CandidateFinder(apis, rules)
    records = {r.product_id: r for r in load_available_records(Path(PRODUCTS_RAW_DIR))}
    for split in ("dev", "test"):
        candidates = []
        token_total = 0
        for product_id in read_product_list(Path(NORMALIZE_EVAL_DIR), split):
            tokens = parse_ingredients(records[product_id].raw_text)
            token_total += len(tokens)
            candidates += finder.find(product_id, tokens)
        path = Path(RULES_PRODUCT_SHEET_DIR) / f"rules_product_review_{split}.csv"
        write_sheet(path, split, candidates)
        print(f"{split}: 토큰 {token_total}개 중 후보 {len(candidates)}개 -> {path}")


if __name__ == "__main__":
    main()
