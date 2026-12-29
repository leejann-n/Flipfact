"""원장 요약: p50/p95와 비용 (Phase 11, ADR-054). 값은 손으로 계산한 것이다."""

from __future__ import annotations

from pathlib import Path

import pytest

from flipfact import config
from flipfact.observability.ledger import LedgerEntry
from flipfact.observability.metrics import format_report, percentile, read_entries, summarize


def entry(**over: object) -> LedgerEntry:
    base: dict = dict(
        time="2026-12-29T12:00:00+09:00",
        request_id="a",
        kind="text",
        granted_mode="full",
        degraded_reason=None,
        outcome="ok",
        calls={"draft_report": 1},
        input_tokens=10,
        output_tokens=5,
        cost_usd=0.002,
        budget_usd=0.05,
        budget_blocked_calls=0,
        day_spent_usd=0.002,
        total_ms=1000,
        node_ms={"draft_report": 800},
        node_cost_usd={"draft_report": 0.002},
    )
    base.update(over)
    return LedgerEntry(**base)


def test_percentile_is_nearest_rank() -> None:
    values = list(range(1, 21))

    assert percentile(values, 0.50) == 10
    assert percentile(values, 0.95) == 19
    assert percentile([7], 0.95) == 7


def test_requests_are_grouped_by_kind_mode_and_whether_the_llm_ran() -> None:
    rows = [
        entry(total_ms=1000, cost_usd=0.001),
        entry(total_ms=3000, cost_usd=0.003),
        entry(calls={}, cost_usd=0.0, total_ms=5, node_ms={}, node_cost_usd={}),
        entry(granted_mode="deterministic", calls={}, cost_usd=0.0, total_ms=7),
    ]

    groups = {(g.kind, g.mode, g.llm_called): g for g in summarize(rows).groups}

    llm = groups[("text", "full", True)]
    assert (llm.n, llm.total_p50, llm.total_p95) == (2, 1000, 3000)
    assert llm.cost_mean == pytest.approx(0.002) and llm.cost_max == pytest.approx(0.003)
    assert groups[("text", "full", False)].n == 1
    assert groups[("text", "deterministic", False)].total_p50 == 7


def test_node_numbers_count_only_requests_where_the_node_ran() -> None:
    rows = [
        entry(node_ms={"draft_report": 800, "verify": 100}, node_cost_usd={"verify": 0.001}),
        entry(node_ms={"draft_report": 600}, node_cost_usd={}),
    ]

    (group,) = summarize(rows).groups
    nodes = {n.node: n for n in group.nodes}

    assert (nodes["draft_report"].n, nodes["draft_report"].p50) == (2, 600)
    assert (nodes["verify"].n, nodes["verify"].p95) == (1, 100)
    # 노드별 비용은 그 묶음의 요청당 평균이다(안 돈 요청은 0) → 합이 요청당 평균과 맞는다
    assert nodes["verify"].cost_mean == pytest.approx(0.0005)


def test_failed_and_degraded_requests_are_left_out_and_counted() -> None:
    rows = [entry(), entry(outcome="error"), entry(degraded_reason="llm_unavailable")]

    summary = summarize(rows)

    assert summary.groups[0].n == 1 and summary.excluded == 2


def test_rows_without_timing_still_count_for_cost() -> None:
    (group,) = summarize([entry(total_ms=None, node_ms={})]).groups

    assert group.total_p50 is None and group.cost_mean == pytest.approx(0.002)


def test_reads_both_plain_lines_and_pasted_deploy_log_lines(tmp_path: Path) -> None:
    line = entry().model_dump_json()
    path = tmp_path / "log.txt"
    path.write_text(
        f"{line}\n{config.SERVICE_LEDGER_ECHO_PREFIX}{line}\n[startup] data=local\n\n",
        encoding="utf-8",
    )

    assert len(read_entries([path])) == 2


def test_the_report_states_the_sample_size() -> None:
    text = format_report(summarize([entry()]))

    assert "| text | full | 1 | 있음 |" in text and "draft_report" in text
