"""rules 평가셋 (b) 라벨 파일을 만든다. (ADR-014)

후보 묶음마다 자동 양성(이름 비교) 또는 사람이 승인한 판단을 적용한다
(`data/manual/rules_product_group_decisions.csv`).
후보가 아닌 토큰은 `no_candidate`로 기록한다. 라벨 파일에는 성분 원문이 없다.
실행: uv run python scripts/make_rules_product_labels.py
"""

import collections
from pathlib import Path

from flipfact.config import DB_PATH, NORMALIZE_EVAL_DIR, PRODUCTS_RAW_DIR, RULES_PRODUCT_LABELS_PATH
from flipfact.eval.regulation_xcheck import load_inputs
from flipfact.eval.rules_product_labels import (
    auto_decisions,
    build_label_rows,
    load_group_decisions,
    write_label_rows,
)
from flipfact.eval.rules_products import CandidateFinder, read_product_list
from flipfact.ingest.products import load_available_records
from flipfact.normalize.parser import parse_ingredients
from flipfact.regulation.index import load_rules

DECISIONS_PATH = Path("data/manual/rules_product_group_decisions.csv")


def main() -> None:
    xrules, apis = load_inputs(Path(DB_PATH))
    finder = CandidateFinder(apis, xrules)
    records = {r.product_id: r for r in load_available_records(Path(PRODUCTS_RAW_DIR))}
    per_split = {}
    for split in ("dev", "test"):
        tokens = {
            pid: parse_ingredients(records[pid].raw_text)
            for pid in read_product_list(Path(NORMALIZE_EVAL_DIR), split)
        }
        candidates = [c for pid, toks in tokens.items() for c in finder.find(pid, toks)]
        per_split[split] = (tokens, candidates)
    all_candidates = [c for _, cands in per_split.values() for c in cands]
    auto = auto_decisions(all_candidates, apis, xrules, load_rules())
    decisions = {**auto, **load_group_decisions(DECISIONS_PATH)}  # 사람이 승인한 판단이 우선한다
    rows = []
    for split, (tokens, candidates) in per_split.items():
        rows += build_label_rows(split, tokens, candidates, decisions)
    write_label_rows(Path(RULES_PRODUCT_LABELS_PATH), rows)
    count = collections.Counter((r["split"], r["label"], r["checked"]) for r in rows)
    for key in sorted(count):
        print(key, count[key])
    manual = load_group_decisions(DECISIONS_PATH)
    print(f"자동 양성 묶음 {len(auto)}개, 사람 승인 묶음 {len(manual)}개")


if __name__ == "__main__":
    main()
