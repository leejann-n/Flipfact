"""검색 평가셋을 만든다 (K8). 성분 단위로 dev:test = 6:4로 나눈 뒤 질문을 만든다.

실행: uv run python scripts/make_retrieval_gold.py
이미 있으면 덮어쓰지 않는다(분할을 동결한다).
"""

from pathlib import Path

from flipfact.config import KNOWLEDGE_DIR, NORMALIZE_EVAL_DIR, RETRIEVAL_GOLD_FILE
from flipfact.eval.retrieval_gold import build_gold, write_gold
from flipfact.rag.knowledge import load_knowledge


def main() -> None:
    base = Path(NORMALIZE_EVAL_DIR)
    existing = [base / s / RETRIEVAL_GOLD_FILE for s in ("dev", "test")]
    if any(p.exists() for p in existing):
        raise SystemExit("검색 평가셋이 이미 있다. 분할을 동결했으므로 덮어쓰지 않는다.")
    items = build_gold(load_knowledge(KNOWLEDGE_DIR))
    write_gold(items, base)
    for split in ("dev", "test"):
        part = [i for i in items if i.split == split]
        ingredients = {i.ingredient_id for i in part}
        print(f"{split}: 질문 {len(part)}건, 성분 {len(ingredients)}개")


if __name__ == "__main__":
    main()
