# ruff: noqa: E501  (한국어 설명 줄 길이)
"""judge 실행: 호출 목록(추정과 실행이 같은 목록을 쓴다), test 기록 거부. LLM은 가짜뿐이다."""

import json
from pathlib import Path

import pytest

from flipfact.eval.judge import JudgePair, PairEvidence
from flipfact.eval.judge_run import (
    Call,
    consistency_calls,
    ensure_labeling_done,
    estimate_calls,
    injected_calls,
    load_items,
    require_dev_records,
    run_calls,
)
from flipfact.eval.judge_sample import Label, build_queue, next_item
from flipfact.eval.report_run import EchoLLM


def pair(n: int, case: str) -> JudgePair:
    evidence = [
        PairEvidence(
            id="R1",
            source_type="regulation",
            ingredient=f"성분{n}",
            text=f"성분{n}은 제한 항목이다.",
            confidence="confirmed",
        )
    ]
    return JudgePair(
        pair_id=f"p{n}",
        case_id=case,
        claim_text=f"성분{n}은 제한 항목이다.",
        source_ids=["R1"],
        evidence=evidence,
        stratum="confirmed",
    )


PAIRS = [pair(i, f"dev-{i % 3:03d}") for i in range(12)]


def ids(calls: list[Call]) -> list[list[str]]:
    return [[p.pair_id for p in c.pairs] for c in calls]


def test_consistency_has_three_conditions_with_the_same_items() -> None:
    calls = consistency_calls(PAIRS, repeats=5, max_items=12, seed=1)

    by_condition: dict[str, list[Call]] = {}
    for call in calls:
        by_condition.setdefault(call.condition, []).append(call)
    assert set(by_condition) == {"same_batch", "single", "shuffled_batch"}
    for condition, group in by_condition.items():
        for repeat in range(5):
            judged = sorted(p.pair_id for c in group if c.repeat == repeat for p in c.pairs)
            assert judged == sorted(p.pair_id for p in PAIRS), (condition, repeat)
    assert all(len(c.pairs) == 1 for c in by_condition["single"])


def test_same_batch_repeats_keep_order_and_shuffled_batches_change_it() -> None:
    calls = consistency_calls(PAIRS, repeats=5, max_items=12, seed=1)

    same = [
        ids([c for c in calls if c.condition == "same_batch" and c.repeat == r]) for r in range(5)
    ]
    shuffled = [
        ids([c for c in calls if c.condition == "shuffled_batch" and c.repeat == r])
        for r in range(5)
    ]
    assert all(s == same[0] for s in same)
    assert any(s != shuffled[0] for s in shuffled)


def test_consistency_samples_whole_cases_up_to_the_item_limit() -> None:
    calls = consistency_calls(PAIRS, repeats=2, max_items=8, seed=1)

    items = {p.pair_id for c in calls for p in c.pairs}
    cases = {p.case_id for c in calls for p in c.pairs}
    assert len(items) == 8 and len(cases) == 2  # 케이스당 4문장이라 2케이스


def test_injected_calls_judge_one_pair_per_call() -> None:
    calls = injected_calls(PAIRS[:3])

    assert ids(calls) == [["p0"], ["p1"], ["p2"]]


def test_run_calls_returns_one_verdict_map_per_condition_and_repeat() -> None:
    echo = EchoLLM()
    calls = consistency_calls(PAIRS[:4], repeats=2, max_items=4, seed=1)

    results = run_calls(echo, calls, "judge_support_v1")

    assert echo.calls == len(calls)
    assert results[("single", 0)] == {p.pair_id: True for p in PAIRS[:4]}


def test_estimate_counts_every_call() -> None:
    calls = injected_calls(PAIRS)

    estimate = estimate_calls(calls, "judge_support_v1", "claude-haiku-5-5")

    assert estimate.calls == 12
    assert 0 < estimate.typical_usd < estimate.worst_usd


def test_records_from_the_test_split_are_refused(tmp_path: Path) -> None:
    (tmp_path / "run_config.json").write_text(
        json.dumps({"split": "test", "llm": "real"}), encoding="utf-8"
    )

    with pytest.raises(SystemExit, match="dev"):
        require_dev_records(tmp_path)

    (tmp_path / "run_config.json").write_text(
        json.dumps({"split": "dev", "llm": "real"}), encoding="utf-8"
    )
    require_dev_records(tmp_path)


def test_the_judge_is_not_run_on_test_pairs_until_labeling_is_finished() -> None:
    """채점이 끝나기 전에 judge를 돌리면 채점하는 사람이 판정을 먼저 볼 수 있다."""
    queue = build_queue(
        [
            pair(i, f"test-{i:03d}").model_copy(update={"stratum": s, "pair_id": f"{s}{i}"})
            for s in ("possible_or_conditional", "confirmed", "knowledge")
            for i in range(15)
        ],
        seed=1,
    )
    labels: list[Label] = []
    with pytest.raises(SystemExit, match="끝나지 않았다"):
        ensure_labeling_done(queue, labels)

    while (item := next_item(queue, labels, stage=1)) is not None:
        labels.append(Label(pair_id=item.pair_id, label="yes"))
    ensure_labeling_done(queue, labels)


def test_saved_items_can_be_judged_again_with_the_same_set(tmp_path: Path) -> None:
    """검사 규칙이 바뀌면 주입 문장을 다시 만들 때 집합이 달라진다. 저장한 문장으로 같은 집합을 다시 판정한다."""
    saved = {
        "items": [
            {
                "pair": PAIRS[0].model_dump(),
                "kind": "weaken",
                "expected_supported": False,
                "supported": True,
                "reason": "x",
            }
        ]
    }
    path = tmp_path / "result.json"
    path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    [item] = load_items(path)

    assert item.pair == PAIRS[0] and item.kind == "weaken" and item.expected_supported is False


def test_judge_is_not_run_during_a_short_second_stage() -> None:
    """층이 모자라면 2단계 합이 30 이하일 수 있다. 총 건수로 1단계라고 보면 채점 중에 judge를 돌리게 된다."""
    strata = ["possible_or_conditional"] * 7 + ["confirmed"] * 19 + ["knowledge"]
    queue = [
        pair(i, f"c{i}").model_copy(update={"pair_id": f"p{i}", "stratum": x})
        for i, x in enumerate(strata)
    ]
    labels: list[Label] = []
    while (item := next_item(queue, labels, stage=1)) is not None:
        labels.append(Label(pair_id=item.pair_id, label="yes"))
    ensure_labeling_done(queue, labels)

    extra = next_item(queue, labels, stage=2)
    assert extra is not None
    with pytest.raises(SystemExit, match="2단계"):
        ensure_labeling_done(queue, [*labels, Label(pair_id=extra.pair_id, label="yes")])
