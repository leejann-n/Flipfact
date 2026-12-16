"""지식 문서를 쓸 성분 최대 50개를 고른다. dev 제품만 읽는다. (K2, ADR-013)

실행: uv run python scripts/select_knowledge_ingredients.py
결과: data/manual/knowledge_ingredients.csv (커밋). 정규화는 exact+fuzzy로만 한다
(빈도 집계용이라 임베딩 단계는 쓰지 않고, 불확실한 매칭은 세지 않는다).
"""

import sqlite3
from collections import defaultdict
from pathlib import Path

from flipfact.config import (
    DB_PATH,
    KNOWLEDGE_SELECTION_PATH,
    NORMALIZE_EVAL_DIR,
    PRODUCTS_RAW_DIR,
)
from flipfact.eval.rules_products import read_product_list
from flipfact.ingest.products import load_available_records
from flipfact.normalize.exact import ExactMatcher
from flipfact.normalize.fuzzy import FuzzyMatcher
from flipfact.normalize.master import MasterTable
from flipfact.normalize.parser import parse_ingredients
from flipfact.normalize.pipeline import NormalizationPipeline
from flipfact.rag.select_ingredients import count_dev_products, select_ingredients, write_selection
from flipfact.regulation.index import RuleIndex, load_rules


def main() -> None:
    master = MasterTable()
    pipeline = NormalizationPipeline([ExactMatcher(master), FuzzyMatcher(master)])
    records = {r.product_id: r for r in load_available_records(Path(PRODUCTS_RAW_DIR))}
    ids_by_product: dict[str, list[str]] = {}
    for product_id in read_product_list(Path(NORMALIZE_EVAL_DIR), "dev"):
        results = (pipeline.match(t.raw) for t in parse_ingredients(records[product_id].raw_text))
        ids_by_product[product_id] = [
            r.ingredient_id for r in results if r.ingredient_id and not r.is_uncertain
        ]
    counts = count_dev_products(ids_by_product)

    rules = load_rules()
    index = RuleIndex(rules)
    annex_rules: dict[str, list[str]] = defaultdict(list)
    annex2: set[str] = set()
    for ingredient_id, name in master.names.items():
        for hit in index.lookup_name(name):
            annex_rules[ingredient_id].append(hit.rule_id)
            if index.rules[hit.rule_id].annex == 2:
                annex2.add(ingredient_id)
    conn = sqlite3.connect(DB_PATH)
    definitions = dict(conn.execute("select id, origin_definition from ingredients"))
    conn.close()

    selected = select_ingredients(
        counts,
        master.names,
        definitions,
        {k: sorted(set(v)) for k, v in annex_rules.items()},
        annex2,
    )
    write_selection(KNOWLEDGE_SELECTION_PATH, selected)
    print(f"dev 제품 {len(ids_by_product)}개, 성분 {len(counts)}종, 선택 {len(selected)}개")
    for item in selected:
        definition = "구체" if item.has_specific_definition else "-"
        print(
            f"{item.selection:9} {item.dev_product_count:2}개 {item.ingredient_id} {item.name_ko}"
            f" 별표 {len(item.annex_rule_ids)} 정의 {definition}"
        )


if __name__ == "__main__":
    main()
