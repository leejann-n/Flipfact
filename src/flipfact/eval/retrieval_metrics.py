"""검색 지표 (K8). chunk가 정답 claim을 하나라도 담으면 관련 있는 chunk로 본다.

그래서 청킹 전략(섹션 단위·claim 단위)이 달라도 같은 기준으로 비교할 수 있다.
- Hit@k: 상위 k개 안에 관련 chunk가 있으면 1
- Recall@k: 정답 claim 중 상위 k개 chunk가 덮는 비율
- MRR: 첫 관련 chunk 순위의 역수(없으면 0)
"""

from collections.abc import Sequence

from pydantic import BaseModel

from flipfact.eval.retrieval_gold import GoldItem
from flipfact.rag.retriever import Evidence


class ItemScore(BaseModel):
    item_id: str
    hit: dict[int, float]
    recall: dict[int, float]
    reciprocal_rank: float


def score_item(item: GoldItem, evidence: Sequence[Evidence], ks: Sequence[int]) -> ItemScore:
    gold = set(item.gold_claim_ids)
    relevant = [bool(gold & set(e.claim_ids)) for e in evidence]
    first = next((rank for rank, ok in enumerate(relevant, start=1) if ok), None)
    hit, recall = {}, {}
    for k in ks:
        top = evidence[:k]
        covered = gold & {c for e in top for c in e.claim_ids}
        hit[k] = 1.0 if any(relevant[:k]) else 0.0
        recall[k] = len(covered) / len(gold)
    return ItemScore(
        item_id=item.item_id,
        hit=hit,
        recall=recall,
        reciprocal_rank=1.0 / first if first else 0.0,
    )


def abstained(evidence: Sequence[Evidence]) -> bool:
    """기권했는가: 가져온 근거가 없으면 기권이다. 하나라도 가져오면 엉뚱한 근거로 센다."""
    return not evidence


def summarize_abstain(results: Sequence[bool]) -> dict[str, float]:
    """기권 문항 결과(True = 올바르게 기권)의 정확도."""
    return {"n_abstain": float(len(results)), "abstain_accuracy": sum(results) / len(results)}


def summarize(scores: Sequence[ItemScore], ks: Sequence[int]) -> dict[str, float]:
    n = len(scores)
    out: dict[str, float] = {"n": float(n)}
    for k in ks:
        out[f"hit@{k}"] = sum(s.hit[k] for s in scores) / n
        out[f"recall@{k}"] = sum(s.recall[k] for s in scores) / n
    out["mrr"] = sum(s.reciprocal_rank for s in scores) / n
    return out
