"""검색 평가 러너 (K8). 전략(청킹)과 모드(필터 유무)를 바꿔 가며 같은 평가셋으로 잰다.

test는 한 번만 돌린다(`--confirm-test`, 기록은 `RETRIEVAL_TEST_RUNS_PATH`). 튜닝은 dev에서만 한다.
평가에는 메모리 저장소를 쓴다(저장소 종류가 순위를 바꾸지 않는다는 것은 테스트로 확인했다).
"""

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

from flipfact import config
from flipfact.clients.embedding import EmbeddingClient, SentenceTransformerClient
from flipfact.clients.vector_store import InMemoryVectorStore
from flipfact.eval.normalize import configure_utf8_output, current_commit, guard_test_run
from flipfact.eval.retrieval_gold import GoldItem, load_gold
from flipfact.eval.retrieval_metrics import score_item, summarize
from flipfact.rag.build_index import build_index
from flipfact.rag.chunking import Strategy
from flipfact.rag.retriever import Retriever


def evaluate(
    items: list[GoldItem],
    embedder: EmbeddingClient,
    strategy: Strategy,
    *,
    use_filter: bool,
    k: int = max(config.RETRIEVAL_EVAL_KS),
    directory: Path = config.KNOWLEDGE_DIR,
) -> dict[str, float]:
    store = InMemoryVectorStore()
    build_index(embedder, store, directory=directory, strategy=strategy)
    retriever = Retriever(embedder, store)
    scores = []
    for item in items:
        ids = [item.ingredient_id] if use_filter else None
        result = retriever.retrieve(item.query, ingredient_ids=ids, k=k)
        scores.append(score_item(item, result.evidence, config.RETRIEVAL_EVAL_KS))
    return summarize(scores, config.RETRIEVAL_EVAL_KS)


def report(split: str, embedder: EmbeddingClient, directory: Path = config.KNOWLEDGE_DIR) -> str:
    items = load_gold(Path(config.NORMALIZE_EVAL_DIR), split)
    lines = [f"검색 평가 split={split} 질문 {len(items)}건 (모델 {embedder.model_name})"]
    header = "전략    필터  " + "  ".join(f"hit@{k} recall@{k}" for k in config.RETRIEVAL_EVAL_KS)
    lines.append(header + "   MRR")
    for strategy in ("section", "claim"):
        for use_filter in (True, False):
            r = evaluate(items, embedder, strategy, use_filter=use_filter, directory=directory)  # type: ignore[arg-type]
            cells = "  ".join(
                f"{r[f'hit@{k}']:.3f}  {r[f'recall@{k}']:.3f}   " for k in config.RETRIEVAL_EVAL_KS
            )
            lines.append(
                f"{strategy:7} {'있음' if use_filter else '없음'}   {cells}  {r['mrr']:.3f}"
            )
    return "\n".join(lines)


def record_test_run(path: Path) -> None:
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        if new:
            writer.writerow(["time", "commit", "suite", "config"])
        frozen = {"embedding_model": config.EMBEDDING_MODEL, "top_k": config.RETRIEVAL_TOP_K}
        writer.writerow(
            [
                datetime.now().isoformat(timespec="seconds"),
                current_commit(),
                "retrieval",
                json.dumps(frozen, ensure_ascii=False, sort_keys=True),
            ]
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="검색 평가")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--confirm-test", action="store_true")
    parser.add_argument("--allow-rerun", action="store_true")
    args = parser.parse_args(argv)
    configure_utf8_output()
    if args.split == "test":
        guard_test_run(
            Path(config.RETRIEVAL_TEST_RUNS_PATH), args.confirm_test, args.allow_rerun, "retrieval"
        )
    print(report(args.split, SentenceTransformerClient(config.EMBEDDING_MODEL)))
    if args.split == "test":
        record_test_run(Path(config.RETRIEVAL_TEST_RUNS_PATH))


if __name__ == "__main__":
    main(sys.argv[1:])
