"""지식 claim 사람 검수용 무작위 표본. (Phase 03 K5, ADR-013)

시드를 고정해 같은 claim 집합이면 같은 표본이 나온다. 검수 결과는 사람이 한 건씩 답한 것만 적는다.
표본 30건에서 오류가 0건이어도 오류율의 95% 상한은 약 10%다(3/n). "오류 없음"의 증명이 아니다.
"""

import csv
import random
from collections.abc import Sequence
from pathlib import Path

from flipfact.config import KNOWLEDGE_REVIEW_SEED, KNOWLEDGE_REVIEW_SIZE
from flipfact.rag.knowledge import KnowledgeClaim, KnowledgeDoc

REVIEW_COLUMNS = ["order", "claim_id", "result", "note"]
RESULTS = ("ok", "error", "unsure")


def sample_claims(
    docs: Sequence[KnowledgeDoc],
    *,
    size: int = KNOWLEDGE_REVIEW_SIZE,
    seed: int = KNOWLEDGE_REVIEW_SEED,
) -> list[KnowledgeClaim]:
    claims = sorted((c for d in docs for c in d.claims), key=lambda c: c.claim_id)
    return random.Random(seed).sample(claims, min(size, len(claims)))


def write_review_sheet(path: Path, sample: Sequence[KnowledgeClaim]) -> None:
    """검수 시트를 만든다. `result`와 `note`는 비워 둔다(사람이 답한 뒤에 채운다)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for order, item in enumerate(sample, start=1):
            writer.writerow({"order": order, "claim_id": item.claim_id, "result": "", "note": ""})


def record_result(path: Path, claim_id: str, result: str, note: str) -> None:
    """사람이 답한 결과를 한 건 기록한다. 시트에 없는 claim이나 이상한 값은 거부한다."""
    if result not in RESULTS:
        raise ValueError(f"result는 {RESULTS} 중 하나여야 한다: {result!r}")
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    matches = [r for r in rows if r["claim_id"] == claim_id]
    if len(matches) != 1:
        raise ValueError(f"검수 시트에 없는 claim: {claim_id}")
    matches[0].update(result=result, note=note)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
