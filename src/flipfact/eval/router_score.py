"""라우터 채점: 정확도와 혼동 행렬 (ADR-002)."""

from collections.abc import Sequence

from pydantic import BaseModel

from flipfact.eval.router_cases import RouterCase


class RouterScore(BaseModel):
    correct: int
    total: int
    confusion: dict[str, dict[str, int]]  # 정답 의도 → 예측 의도 → 건수

    @property
    def accuracy(self) -> float:
        return self.correct / self.total


def score(cases: Sequence[RouterCase], predicted: Sequence[str]) -> RouterScore:
    confusion: dict[str, dict[str, int]] = {}
    for case, intent in zip(cases, predicted, strict=True):
        row = confusion.setdefault(case.intent, {})
        row[intent] = row.get(intent, 0) + 1
    correct = sum(row.get(intent, 0) for intent, row in confusion.items())
    return RouterScore(correct=correct, total=len(cases), confusion=confusion)
