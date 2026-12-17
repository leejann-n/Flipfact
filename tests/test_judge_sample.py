# ruff: noqa: E501  (한국어 설명 줄 길이)
"""사람 채점 표본(ADR-023의 층·단계·케이스 상한), 채점 순서, 신뢰도 계산."""

from pathlib import Path

import pytest

from flipfact import config
from flipfact.eval.judge import JudgePair, PairEvidence
from flipfact.eval.judge_sample import (
    Label,
    build_queue,
    next_item,
    read_labels,
    record_label,
    reliability_report,
    stage_complete,
    valid_counts,
)

STRATA = ["possible_or_conditional", "confirmed", "knowledge"]


def pair(n: int, stratum: str, case: str) -> JudgePair:
    evidence = [
        PairEvidence(
            id="R1", source_type="regulation", ingredient="x", text="근거", confidence="confirmed"
        )
    ]
    return JudgePair(
        pair_id=f"{stratum[:4]}{n:03d}",
        case_id=case,
        claim_text=f"문장{n}",
        source_ids=["R1"],
        evidence=evidence,
        stratum=stratum,
    )  # type: ignore[arg-type]


def pool(per_stratum: int = 40, per_case: int = 2) -> list[JudgePair]:
    return [pair(i, s, f"{s[:4]}-{i // per_case}") for s in STRATA for i in range(per_stratum)]


def label_all(queue, stage: int, answer: str = "yes") -> list[Label]:  # type: ignore[no-untyped-def]
    labels: list[Label] = []
    while (item := next_item(queue, labels, stage=stage)) is not None:
        labels.append(Label(pair_id=item.pair_id, label=answer))  # type: ignore[arg-type]
    return labels


def test_queue_is_seeded_and_limits_claims_per_case() -> None:
    queue = build_queue(pool(per_case=10), seed=1)

    assert [p.pair_id for p in queue] == [p.pair_id for p in build_queue(pool(per_case=10), seed=1)]
    assert [p.pair_id for p in queue] != [p.pair_id for p in build_queue(pool(per_case=10), seed=2)]
    per_case: dict[str, int] = {}
    for item in queue:
        per_case[item.case_id] = per_case.get(item.case_id, 0) + 1
    assert max(per_case.values()) == config.JUDGE_MAX_CLAIMS_PER_CASE


def test_stage_one_asks_exactly_the_stratified_thirty() -> None:
    queue = build_queue(pool(), seed=1)

    labels = label_all(queue, stage=1)

    assert len(labels) == 30
    assert valid_counts(queue, labels) == {
        "possible_or_conditional": 12,
        "confirmed": 9,
        "knowledge": 9,
    }
    assert stage_complete(queue, labels, stage=1) and not stage_complete(queue, labels, stage=2)


def test_stage_two_continues_to_fifty_without_repeating_items() -> None:
    queue = build_queue(pool(), seed=1)
    first = label_all(queue, stage=1)

    second = first[:]
    while (item := next_item(queue, second, stage=2)) is not None:
        second.append(Label(pair_id=item.pair_id, label="no"))

    assert len(second) == 50 and len({x.pair_id for x in second}) == 50
    assert valid_counts(queue, second) == {
        "possible_or_conditional": 20,
        "confirmed": 15,
        "knowledge": 15,
    }


def test_unsure_answers_do_not_fill_the_quota() -> None:
    queue = build_queue(pool(), seed=1)
    first = next_item(queue, [], stage=1)
    assert first is not None
    labels = [Label(pair_id=first.pair_id, label="unsure")]

    while (item := next_item(queue, labels, stage=1)) is not None:
        labels.append(Label(pair_id=item.pair_id, label="yes"))

    assert len(labels) == 31  # 판단 불가 1건은 30에 세지 않고 같은 층에서 하나를 더 묻는다
    assert sum(valid_counts(queue, labels).values()) == 30


def test_a_short_stratum_is_reported_not_filled_from_another(tmp_path: Path) -> None:
    small = [p for p in pool() if not (p.stratum == "knowledge" and p.pair_id > "know004")]
    queue = build_queue(small, seed=1)

    labels = label_all(queue, stage=1)

    assert valid_counts(queue, labels)["knowledge"] == 5 and len(labels) == 26
    assert not stage_complete(queue, labels, stage=1)


def test_labels_are_appended_and_cannot_be_overwritten_silently(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    record_label(path, "p1", "yes")
    record_label(path, "p2", "unsure", note="근거가 애매")

    assert [(x.pair_id, x.label, x.note) for x in read_labels(path)] == [
        ("p1", "yes", ""),
        ("p2", "unsure", "근거가 애매"),
    ]
    with pytest.raises(ValueError, match="p1"):
        record_label(path, "p1", "no")
    record_label(path, "p1", "no", replace=True)
    assert {x.pair_id: x.label for x in read_labels(path)} == {"p1": "no", "p2": "unsure"}
    with pytest.raises(ValueError, match="yes"):
        record_label(path, "p3", "maybe")


def judged(queue, labels, flip: int = 0) -> dict[str, bool | None]:  # type: ignore[no-untyped-def]
    """사람과 같은 답을 하되 앞의 `flip`개는 반대로 답한다."""
    out: dict[str, bool | None] = {}
    for i, x in enumerate(labels):
        out[x.pair_id] = (x.label == "yes") != (i < flip)
    return out


def mixed_labels(queue) -> list[Label]:  # type: ignore[no-untyped-def]
    labels: list[Label] = []
    while (item := next_item(queue, labels, stage=1)) is not None:
        labels.append(Label(pair_id=item.pair_id, label="no" if len(labels) % 3 == 0 else "yes"))
    return labels


def test_reliability_reports_kappa_interval_and_the_adr_status() -> None:
    queue = build_queue(pool(), seed=1)
    labels = mixed_labels(queue)

    report = reliability_report(queue, labels, judged(queue, labels, flip=1))

    assert report["n"] == 30 and report["stage"] == 1
    assert 0.8 < report["kappa"] <= 1.0  # type: ignore[operator]
    low, high = report["kappa_interval"]["low"], report["kappa_interval"]["high"]  # type: ignore[index]
    assert low <= report["kappa"] <= high  # type: ignore[operator]
    assert report["status"] == "indicator"
    assert set(report["agreement_by_stratum"]) == set(STRATA)  # type: ignore[arg-type]


def test_a_judge_that_disagrees_is_marked_reference_only() -> None:
    queue = build_queue(pool(), seed=1)
    labels = mixed_labels(queue)

    report = reliability_report(queue, labels, {x.pair_id: True for x in labels})

    assert report["kappa"] == pytest.approx(0.0) and report["status"] == "reference"


def test_missing_verdicts_count_as_unsupported() -> None:
    queue = build_queue(pool(), seed=1)
    labels = mixed_labels(queue)
    verdicts = judged(queue, labels)
    verdicts[labels[1].pair_id] = None  # 사람은 yes

    report = reliability_report(queue, labels, verdicts)

    assert report["missing_verdicts"] == 1 and report["agreement"]["hit"] == 29  # type: ignore[index]


def test_reliability_refuses_an_unfinished_stage() -> None:
    queue = build_queue(pool(), seed=1)
    labels = mixed_labels(queue)[:20]

    with pytest.raises(ValueError, match="30"):
        reliability_report(queue, labels, judged(queue, labels))


def short_queue(confirmed: int = 19):  # type: ignore[no-untyped-def]
    """첫 test 실행의 모양: 가능·조건부 7, 확정 19, 지식 1. 2단계까지 가도 합이 30이 안 된다."""
    limits = {"possible_or_conditional": 7, "confirmed": confirmed, "knowledge": 1}
    return build_queue([p for p in pool() if int(p.pair_id[4:]) < limits[p.stratum]], seed=1)


def test_stage_two_is_recognised_even_when_short_strata_keep_the_total_under_thirty() -> None:
    queue = short_queue()
    first = label_all(queue, stage=1)
    extra = next_item(queue, first, stage=2)
    assert len(first) == 17 and extra is not None and extra.stratum == "confirmed"
    partial = [*first, Label(pair_id=extra.pair_id, label="yes")]

    with pytest.raises(ValueError, match="2단계"):
        reliability_report(queue, partial, judged(queue, partial))

    full = partial[:]
    while (item := next_item(queue, full, stage=2)) is not None:
        full.append(Label(pair_id=item.pair_id, label="no"))
    report = reliability_report(queue, full, judged(queue, full))
    assert report["stage"] == 2 and report["n"] == 23


def test_an_ambiguous_first_stage_extends_only_if_something_is_left_to_label() -> None:
    for confirmed, expected in ((19, "extend"), (9, "reference")):
        queue = short_queue(confirmed)
        labels = label_all(queue, stage=1)  # 전부 yes라 kappa를 계산할 수 없다(애매함)

        report = reliability_report(queue, labels, judged(queue, labels))

        assert report["stage"] == 1 and report["status"] == expected, confirmed
