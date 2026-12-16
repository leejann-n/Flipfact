"""검색 평가셋에 바꿔 말한 문항과 기권 문항을 더한다 (ADR-017 보강). 기존 50건은 건드리지 않는다.

실행: uv run python scripts/make_retrieval_gold_extra.py
이미 있으면 덮어쓰지 않는다. 출력에는 건수만 낸다(test 문항 내용은 보지 않는다).
"""

from pathlib import Path

from flipfact.config import KNOWLEDGE_DIR, NORMALIZE_EVAL_DIR, RETRIEVAL_GOLD_EXTRA_FILE
from flipfact.eval.retrieval_gold import build_extra_gold, load_gold, write_extra_gold
from flipfact.rag.knowledge import load_knowledge


def main() -> None:
    base = Path(NORMALIZE_EVAL_DIR)
    if any((base / s / RETRIEVAL_GOLD_EXTRA_FILE).exists() for s in ("dev", "test")):
        raise SystemExit("보강 문항이 이미 있다. 덮어쓰지 않는다.")
    base_items = load_gold(base, "dev") + load_gold(base, "test")
    extras = build_extra_gold(load_knowledge(KNOWLEDGE_DIR), base_items)
    write_extra_gold(extras, base)
    for split in ("dev", "test"):
        part = [i for i in extras if i.split == split]
        kinds = {k: sum(1 for i in part if i.kind == k) for k in ("paraphrase", "abstain")}
        print(f"{split}: {kinds}")


if __name__ == "__main__":
    main()
