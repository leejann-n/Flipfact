# ruff: noqa: E501
"""Stage 3 임베딩 모델 후보를 **dev로만** 비교하고 임계값을 정한다 (ADR-010).

데이터: 잔여 집단 = exact+fuzzy가 못 맞힌 dev 항목(실제 dev 라벨 + 합성 스트레스 dev).
선택 규칙(결과를 보기 전에 정함): 잔여 집단 F1이 가장 큰 모델. 차이가 0.005 이내이면 더 작은(빠른) 모델.
임계값: 그 모델에서 F1 최대, 같으면 더 높은(보수적인) 임계값. test와 스트레스 test는 읽지 않는다.
"""

import json
import sys
import time
from collections import defaultdict
from pathlib import Path

from flipfact.clients.embedding import SentenceTransformerClient
from flipfact.config import (
    EMBEDDING_MODELS,
    NORMALIZE_EVAL_DIR,
    NORMALIZE_RESULTS_DIR,
    PRODUCTS_RAW_DIR,
    STRESS_DIR,
)
from flipfact.eval.normalize import build_items
from flipfact.eval.normalize_gold import read_labels
from flipfact.eval.normalize_stress import cases_path, read_cases
from flipfact.ingest.products import load_available_records
from flipfact.normalize.embedding import EmbeddingMatcher
from flipfact.normalize.exact import ExactMatcher
from flipfact.normalize.fuzzy import FuzzyMatcher
from flipfact.normalize.master import MasterTable
from flipfact.normalize.pipeline import NormalizationPipeline

THRESHOLDS = [round(0.40 + 0.01 * i, 2) for i in range(0, 60)]  # 0.40 ~ 0.99
SMALL_MODEL_TIE = 0.005


def dev_cases(master: MasterTable) -> list[dict]:
    """모든 dev 항목: text, gold(성분 id 집합, 빈 집합 = 매칭 없음이 정답), group."""
    cases = [
        {
            "text": c.text,
            "gold": {c.ingredient_id} if c.ingredient_id else set(),
            "group": f"stress:{c.perturbation}",
        }
        for c in read_cases(cases_path(Path(STRESS_DIR), "dev"))
    ]
    labels = read_labels(Path(NORMALIZE_EVAL_DIR) / "normalize_labels.csv")
    for item in build_items("dev", load_available_records(PRODUCTS_RAW_DIR), labels):
        if item.label.kind in ("parse_error", "ambiguous"):
            continue
        gold = set(item.label.ingredient_ids) if item.label.kind == "ingredient" else set()
        cases.append({"text": item.token.text, "gold": gold, "group": "real"})
    return cases


def f1(precision: float | None, recall: float | None) -> float:
    return 0.0 if not precision or not recall else 2 * precision * recall / (precision + recall)


def evaluate_model(name: str, master: MasterTable, cases: list[dict], residual: list[dict]) -> dict:
    started = time.time()
    matcher = EmbeddingMatcher(master, SentenceTransformerClient(name), threshold=0.0)
    index_seconds = time.time() - started
    # (A) 임베딩만으로 1등이 맞는가: 정답이 있는 항목만, 유형별. 임계값은 보지 않는다.
    positives = [c for c in cases if c["gold"]]
    tops = matcher.top([c["text"] for c in positives], limit=1)
    by_group: dict[str, list[bool]] = defaultdict(list)
    for case, found in zip(positives, tops, strict=True):
        _via, ids = master.lookup(found[0][0])  # type: ignore[misc]
        by_group[case["group"]].append(ids[0] in case["gold"])
    top1 = {g: sum(v) / len(v) for g, v in sorted(by_group.items())}
    # (B) 잔여 집단에서 임계값별 정밀도·재현율
    res_tops = matcher.top([c["text"] for c in residual], limit=1)
    scored = []
    for case, found in zip(residual, res_tops, strict=True):
        key, score = found[0]
        _via, ids = master.lookup(key)  # type: ignore[misc]
        scored.append((score, ids[0], case["gold"]))
    total_pos = sum(bool(g) for _s, _i, g in scored)
    curve = []
    for t in THRESHOLDS:
        acc = [(i, g) for s, i, g in scored if s >= t]
        correct = sum(i in g for i, g in acc)
        p = correct / len(acc) if acc else None
        r = correct / total_pos if total_pos else None
        curve.append(
            {
                "threshold": t,
                "accepted": len(acc),
                "correct": correct,
                "precision": p,
                "recall": r,
                "f1": f1(p, r),
            }
        )
    best = max(
        (r for r in curve if r["precision"] is not None),
        key=lambda r: (round(r["f1"], 6), r["threshold"]),
    )
    return {
        "model": name,
        "index_seconds": round(index_seconds, 1),
        "top1": top1,
        "best": best,
        "curve": curve,
        "residual_pos": total_pos,
        "residual_neg": len(scored) - total_pos,
    }


def main() -> None:
    names = sys.argv[1:] or list(EMBEDDING_MODELS)
    master = MasterTable()
    cases = dev_cases(master)
    pipeline = NormalizationPipeline([ExactMatcher(master), FuzzyMatcher(master)])
    residual = [c for c in cases if pipeline.match(c["text"]).ingredient_id is None]
    print(
        f"dev 항목 {len(cases)}건, exact+fuzzy 잔여 {len(residual)}건 (정답 있음 {sum(bool(c['gold']) for c in residual)}, 매칭 없음이 정답 {sum(not c['gold'] for c in residual)})",
        flush=True,
    )
    out = Path(NORMALIZE_RESULTS_DIR) / "embedding_compare_dev.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    results = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    for name in names:
        result = evaluate_model(name, master, cases, residual)
        results[name] = result
        out.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
        b = result["best"]
        print(
            f"{name}: 색인 {result['index_seconds']}초, 최적 임계값 {b['threshold']}: 정밀도 {b['precision']:.3f} 재현율 {b['recall']:.3f} F1 {b['f1']:.3f}",
            flush=True,
        )
        print(
            "   top-1(임계값 없이):",
            {k: round(v, 3) for k, v in result["top1"].items()},
            flush=True,
        )


if __name__ == "__main__":
    main()
