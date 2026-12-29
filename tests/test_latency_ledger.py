"""원장의 시간·노드별 비용 칸 (Phase 11, ADR-054). 시계와 LLM은 가짜다. 실제 호출 없음."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fakes_agent import GOOD, TEXT, make_deps, make_retriever, supported
from flipfact.clients.llm import FakeLLM
from flipfact.observability.ledger import RequestLedger
from flipfact.service.factory import make_service_factory
from flipfact.service.guarded import GuardedAnalysis
from flipfact.service.limits import UsageLimiter
from flipfact.service.models import AnalysisRequest, ResultEvent

PRICED = "claude-haiku-5-5"


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class SlowLLM(FakeLLM):
    """호출할 때마다 가짜 시계를 정해진 만큼 앞으로 돌린다."""

    model = PRICED
    max_output_tokens = 1000

    def __init__(self, clock: Clock, seconds: float, responses: list) -> None:
        super().__init__(responses)
        self._clock, self._seconds = clock, seconds

    def complete_structured(self, messages, schema):  # type: ignore[no-untyped-def]
        self._clock.now += self._seconds
        return super().complete_structured(messages, schema)


@pytest.fixture
def retriever(tmp_path: Path):  # type: ignore[no-untyped-def]
    return make_retriever(tmp_path)


def guarded(retriever, path: Path, clock: Clock) -> GuardedAnalysis:  # type: ignore[no-untyped-def]
    factory = make_service_factory(
        make_deps(retriever, llm=None, judge=None),
        llm_builder=lambda: SlowLLM(clock, 2.0, [GOOD]),
        judge_builder=lambda: SlowLLM(clock, 0.5, [supported(0, 1)]),
    )
    return GuardedAnalysis(UsageLimiter(), factory, ledger=RequestLedger(path), clock=clock)


def row(path: Path) -> dict:
    (line,) = path.read_text(encoding="utf-8").splitlines()
    return json.loads(line)


def test_each_node_gets_its_own_time(retriever, tmp_path: Path) -> None:
    clock = Clock()
    path = tmp_path / "l.jsonl"

    guarded(retriever, path, clock).run(AnalysisRequest(text=TEXT), None)

    got = row(path)
    assert got["node_ms"]["draft_report"] == 2000
    assert got["node_ms"]["verify"] == 500
    assert got["node_ms"]["normalize"] == 0
    assert got["total_ms"] == 2500


def test_time_the_reader_spends_between_events_is_not_counted(retriever, tmp_path: Path) -> None:
    clock = Clock()
    path = tmp_path / "l.jsonl"

    for _ in guarded(retriever, path, clock).stream(AnalysisRequest(text=TEXT), None):
        clock.now += 10.0  # 화면이 진행 표시를 그리는 시간

    assert row(path)["total_ms"] == 2500


def test_node_cost_adds_up_to_the_request_cost(retriever, tmp_path: Path) -> None:
    path = tmp_path / "l.jsonl"

    guarded(retriever, path, Clock()).run(AnalysisRequest(text=TEXT), None)

    got = row(path)
    assert set(got["node_cost_usd"]) == {"draft_report", "verify"}
    assert sum(got["node_cost_usd"].values()) == pytest.approx(got["cost_usd"])


def test_timing_never_carries_input_text(retriever, tmp_path: Path) -> None:
    path = tmp_path / "l.jsonl"

    guarded(retriever, path, Clock()).run(AnalysisRequest(text=TEXT), "session-secret")

    line = path.read_text(encoding="utf-8")
    assert not any(word in line for word in ("정제수", "메탄올", "session-secret"))


def test_an_unknown_node_name_is_dropped_and_the_request_still_succeeds(tmp_path: Path) -> None:
    from flipfact.service.models import ProgressEvent

    class Odd:
        def stream(self, request):  # type: ignore[no-untyped-def]
            yield ProgressEvent(node="정제수, 메탄올", label="x")
            raise RuntimeError("boom")

    path = tmp_path / "l.jsonl"
    app = GuardedAnalysis(UsageLimiter(), lambda meter, guard: Odd(), RequestLedger(path))

    with pytest.raises(RuntimeError, match="boom"):
        app.run(AnalysisRequest(text=TEXT), None)

    assert row(path)["node_ms"] == {}
    assert ResultEvent  # 결과 이벤트 없이 끝나도 원장은 남는다
