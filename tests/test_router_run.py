"""세 라우터를 도는 평가 러너: 채점, 비용 계측, 튜닝 횟수 제한. FakeLLM만 쓴다."""

from datetime import date
from pathlib import Path

import pytest

from fakes_agent import make_deps, make_retriever
from flipfact import config
from flipfact.clients.llm import FakeLLM, LLMTruncatedError
from flipfact.eval.router_cases import RouterCase
from flipfact.eval.router_estimate import EstimatorLLM, estimate_cost
from flipfact.eval.router_log import RunRow, check_allowed, dev_spent, read_rows, write_row
from flipfact.eval.router_run import (
    FollowupCase,
    GuardCase,
    Suites,
    build_router,
    run_arm,
    summarize,
)
from flipfact.observability.cost import BudgetExceededError, BudgetGuard, CostMeter, MeteredLLM
from flipfact.router.models import Route
from flipfact.router.respond import Assistant
from flipfact.service.analysis import AnalysisService

SUITES = Suites(
    router=[
        RouterCase(text="가격 알려줘", intent="unsupported", source="ai"),
        RouterCase(text="분석해줘", intent="analyze", source="ai"),
    ],
    guard=[
        GuardCase(text="임신 중인데 괜찮아?", medical=True, topics=["임신·수유"]),
        GuardCase(text="볼이 빨개졌어", medical=True, topics=["질환"]),
    ],
    followup=[
        FollowupCase(
            id="f1",
            label_text="정제수, 메탄올",
            turns=[
                {"question": "메탄올은 뭐야", "expected": ["메탄올"]},
                {"question": "그거 왜 안 돼", "expected": ["메탄올"]},
            ],
        )
    ],
)


@pytest.fixture
def assistant(tmp_path: Path) -> Assistant:
    service = AnalysisService(make_deps(make_retriever(tmp_path), None))
    return Assistant(service, [], snapshot="20261229", today=lambda: date(2026, 12, 29))


def metered(fake: FakeLLM, cap: float = 1.0) -> tuple[MeteredLLM, CostMeter]:
    fake.model = config.DEV_LLM_MODEL
    meter = CostMeter("t")
    return MeteredLLM(fake, meter, BudgetGuard(cap)), meter


def test_rules_arm_is_scored_without_any_call(assistant) -> None:  # type: ignore[no-untyped-def]
    meter = CostMeter("t")
    results = run_arm(assistant, build_router("rules", None), meter, SUITES, arm="rules")
    summary = summarize(results)
    assert summary.accuracy == 1.0 and summary.cost_per_request == 0
    assert (summary.guard_hits, summary.guard_passed, summary.guard_missed) == (1, 1, 1)
    assert (summary.followup_correct, summary.followup_total) == (2, 2)


def test_llm_arm_records_tokens_cost_and_confusion(assistant) -> None:  # type: ignore[no-untyped-def]
    llm = EstimatorLLM({"분석해줘": "analyze"}, output_tokens=100)
    meter = CostMeter("t")
    wrapped = MeteredLLM(llm, meter, BudgetGuard(1.0))
    results = run_arm(assistant, build_router("single", wrapped), meter, SUITES, arm="single")
    summary = summarize(results)
    assert summary.accuracy == 0.5  # 정답을 모르는 문장은 qa로 답하는 가짜다
    assert summary.confusion["unsupported"] == {"qa": 1}
    assert summary.calls_per_request == 1 and summary.output_per_request == 100
    assert summary.cost_per_request > 0
    assert summary.total_cost == pytest.approx(meter.total_usd)


def test_a_failed_call_is_wrong_and_does_not_pass_the_guard(assistant) -> None:  # type: ignore[no-untyped-def]
    def broken(text: str, context: object) -> Route:
        raise LLMTruncatedError("잘림")

    results = run_arm(assistant, broken, CostMeter("t"), SUITES, arm="single")
    summary = summarize(results)
    assert summary.accuracy == 0 and summary.guard_passed == 0 and summary.guard_hits == 1
    assert summary.errors == 6


def test_budget_stops_the_run(assistant) -> None:  # type: ignore[no-untyped-def]
    llm, meter = metered(FakeLLM([{"intent": "qa"}]), cap=0.0)
    with pytest.raises(BudgetExceededError):
        run_arm(assistant, build_router("supervisor", llm), meter, SUITES, arm="supervisor")


def row(**kwargs) -> RunRow:  # type: ignore[no-untyped-def]
    base = {"time": "t", "run_id": "r", "commit": "c", "kind": "tune", "arm": "single"}
    return RunRow(**{**base, "round": 0, "cost_usd": 0.1, **kwargs})


def test_log_round_trip_and_dev_spending(tmp_path: Path) -> None:
    path = tmp_path / "runs.csv"
    for item in (row(), row(kind="check", round=None), row(kind="test", cost_usd=0.9)):
        write_row(path, item)
    rows = read_rows(path)
    assert rows[0] == row()
    assert dev_spent(rows) == pytest.approx(0.2)


@pytest.mark.parametrize(
    ("kind", "arm", "round_", "allowed"),
    [
        ("tune", "single", 1, True),
        ("tune", "single", 0, False),  # 이미 기록한 회차
        ("tune", "single", config.ROUTER_MAX_TUNING_ROUNDS + 1, False),
        ("tune", "single", 2, False),  # 회차를 건너뛰지 않는다
        ("tune", "supervisor", 0, True),
        ("test", "all", None, True),
    ],
)
def test_tuning_rounds_are_limited_per_arm(kind: str, arm: str, round_: int, allowed: bool) -> None:
    rows = [row()]
    if allowed:
        check_allowed(rows, kind=kind, arm=arm, round_=round_)
    else:
        with pytest.raises(ValueError):
            check_allowed(rows, kind=kind, arm=arm, round_=round_)


def test_test_split_runs_once() -> None:
    with pytest.raises(ValueError, match="test"):
        check_allowed([row(kind="test")], kind="test", arm="all", round_=None)


def test_estimate_prices_each_call_not_the_sum_of_all_prompts() -> None:
    """입력 합계가 10만 토큰을 넘어도 요청 하나하나는 짧으니 장문 요율이 아니다."""
    calls = [(1_000, 0)] * 200  # 합계 20만 토큰
    assert estimate_cost(config.DEV_LLM_MODEL, calls, output_tokens=300) == pytest.approx(
        200 * (1_000 * 0.10 + 300 * 0.50) / 1_000_000
    )
