"""라우터 채점: 정확도와 혼동 행렬."""

from flipfact.eval.router_cases import RouterCase
from flipfact.eval.router_score import score


def case(intent: str) -> RouterCase:
    return RouterCase(text=intent, intent=intent, source="ai")  # type: ignore[arg-type]


def test_accuracy_and_confusion_counts() -> None:
    result = score([case("qa"), case("qa"), case("recall")], ["qa", "analyze", "recall"])
    assert result.correct == 2 and result.total == 3
    assert result.accuracy == 2 / 3
    assert result.confusion["qa"] == {"qa": 1, "analyze": 1}
    assert result.confusion["recall"] == {"recall": 1}
