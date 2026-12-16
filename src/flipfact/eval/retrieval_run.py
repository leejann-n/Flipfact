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
from flipfact.eval.normalize import (
    configure_utf8_output,
    current_commit,
    guard_test_run,
    require_clean_worktree,
)
from flipfact.eval.retrieval_gold import GoldItem, load_gold
from flipfact.eval.retrieval_metrics import (
    abstained,
    score_item,
    summarize,
    summarize_abstain,
)
from flipfact.rag.build_index import build_index
from flipfact.rag.chunking import Strategy
from flipfact.rag.retriever import Retriever
from flipfact.rag.section_router import route_section


def evaluate(
    items: list[GoldItem],
    embedder: EmbeddingClient,
    strategy: Strategy,
    *,
    use_filter: bool,
    route: bool = False,
    k: int = max(config.RETRIEVAL_EVAL_KS),
    directory: Path = config.KNOWLEDGE_DIR,
) -> dict[str, float]:
    """답할 수 있는 문항은 Hit/Recall/MRR, 기권 문항은 기권 정확도를 낸다(없으면 키가 없다).

    `route`가 켜지면 질문에서 섹션을 알아내 섹션으로도 거른다(`rag/section_router.py`).
    """
    store = InMemoryVectorStore()
    build_index(embedder, store, directory=directory, strategy=strategy)
    retriever = Retriever(embedder, store)
    scores, abstain_results = [], []
    for item in items:
        ids = [item.ingredient_id] if use_filter else None
        section = route_section(item.query) if route else None
        evidence = retriever.retrieve(item.query, ingredient_ids=ids, section=section, k=k).evidence
        if item.expect_abstain:
            abstain_results.append(abstained(evidence))
        else:
            scores.append(score_item(item, evidence, config.RETRIEVAL_EVAL_KS))
    out = summarize(scores, config.RETRIEVAL_EVAL_KS) if scores else {}
    if abstain_results:
        out.update(summarize_abstain(abstain_results))
    return out


def report(split: str, embedder: EmbeddingClient, directory: Path = config.KNOWLEDGE_DIR) -> str:
    items = load_gold(Path(config.NORMALIZE_EVAL_DIR), split, include_extra=True)
    groups = {
        "틀 질문": [i for i in items if i.kind == "frame"],
        "바꿔 말한 질문": [i for i in items if i.kind == "paraphrase"],
        "답할 수 있는 질문 전체": [i for i in items if not i.expect_abstain],
        "기권 질문": [i for i in items if i.expect_abstain],
    }
    lines = [
        f"검색 평가 split={split} (모델 {embedder.model_name}) "
        + ", ".join(f"{name} {len(group)}건" for name, group in groups.items())
    ]
    ks = config.RETRIEVAL_EVAL_KS
    for use_filter in (True, False):
        for route in (False, True):
            if route and not use_filter:
                continue
            filter_text = "있음" if use_filter else "없음"
            mode = f"성분 필터 {filter_text}, 섹션 라우팅 {'켬' if route else '끔'}"
            lines += ["", f"[{mode}] 청킹=section"]
            for name, group in groups.items():
                r = evaluate(
                    group,
                    embedder,
                    "section",
                    use_filter=use_filter,
                    route=route,
                    directory=directory,
                )  # type: ignore[arg-type]
                if "abstain_accuracy" in r:
                    lines.append(
                        f"  {name}: 기권 정확도 {r['abstain_accuracy']:.3f} "
                        f"({r['n_abstain']:.0f}건)"
                    )
                else:
                    cells = " ".join(
                        f"hit@{k} {r[f'hit@{k}']:.3f} recall@{k} {r[f'recall@{k}']:.3f}" for k in ks
                    )
                    lines.append(f"  {name}: {cells} MRR {r['mrr']:.3f}")
    return "\n".join(lines)


def record_test_run(path: Path) -> None:
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        if new:
            writer.writerow(["time", "commit", "suite", "config"])
        frozen = {
            "primary_mode": "성분 필터 + 섹션 라우팅, 청킹 section",
            "embedding_model": config.EMBEDDING_MODEL,
            "top_k": config.RETRIEVAL_TOP_K,
            "eval_ks": list(config.RETRIEVAL_EVAL_KS),
            "gold_seed": config.RETRIEVAL_EVAL_SEED,
        }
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
        require_clean_worktree()
    print(report(args.split, SentenceTransformerClient(config.EMBEDDING_MODEL)))
    if args.split == "test":
        record_test_run(Path(config.RETRIEVAL_TEST_RUNS_PATH))


if __name__ == "__main__":
    main(sys.argv[1:])
