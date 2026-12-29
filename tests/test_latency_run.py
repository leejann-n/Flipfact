"""지연·비용 측정 러너 (Phase 11, ADR-054). 가짜 LLM만 쓴다."""

from __future__ import annotations

from pathlib import Path

import pytest

from fakes_agent import GOOD, TEXT, make_deps, make_retriever, supported
from flipfact.clients.llm import FakeLLM, LLMUnavailableError
from flipfact.eval.latency_run import measure
from flipfact.eval.report_cases import ReportCase
from flipfact.service.factory import make_service_factory


class Priced(FakeLLM):
    model = "claude-haiku-5-5"
    max_output_tokens = 1000


@pytest.fixture
def retriever(tmp_path: Path):  # type: ignore[no-untyped-def]
    return make_retriever(tmp_path)


def cases(n: int) -> list[ReportCase]:
    return [
        ReportCase(id=f"dev-{i:03d}", kind="general", ingredients_text=TEXT, expected_tokens=[])
        for i in range(n)
    ]


def factory(retriever, llm=None, judge=None):  # type: ignore[no-untyped-def]
    return make_service_factory(
        make_deps(retriever, llm=None, judge=None),
        llm_builder=llm,
        judge_builder=judge,
    )


def paid(retriever):  # type: ignore[no-untyped-def]
    return factory(retriever, lambda: Priced([GOOD]), lambda: Priced([supported(0, 1)]))


def test_every_case_is_measured_the_given_number_of_times(retriever) -> None:  # type: ignore[no-untyped-def]
    result = measure(factory(retriever), cases(2), mode="deterministic", repeats=3, cap_usd=0.0)

    assert len(result.entries) == 6 and result.stopped is None
    assert all(e.total_ms is not None and e.cost_usd == 0 for e in result.entries)


def test_the_warm_up_request_is_not_recorded(retriever) -> None:  # type: ignore[no-untyped-def]
    built = []
    inner = factory(retriever)

    def counting(meter, guard):  # type: ignore[no-untyped-def]
        built.append(1)
        return inner(meter, guard)

    result = measure(counting, cases(1), mode="deterministic", repeats=1, cap_usd=0.0)

    assert len(built) == 2 and len(result.entries) == 1


def test_it_stops_before_a_request_that_could_pass_the_cap(retriever) -> None:  # type: ignore[no-untyped-def]
    result = measure(
        paid(retriever), cases(5), mode="full", repeats=1, cap_usd=0.0101, per_request_usd=0.01
    )

    # 첫 요청 뒤에는 남은 금액이 요청 최악치보다 작아진다
    assert len(result.entries) == 1 and result.stopped == "cap"
    assert result.spent_usd <= 0.0101


def test_it_stops_when_the_api_stops_answering(retriever) -> None:  # type: ignore[no-untyped-def]
    class Down(Priced):
        def complete_structured(self, messages, schema):  # type: ignore[no-untyped-def]
            raise LLMUnavailableError("x")

    result = measure(
        factory(retriever, lambda: Down([]), lambda: Down([])),
        cases(3),
        mode="full",
        repeats=1,
        cap_usd=1.0,
    )

    assert len(result.entries) == 1 and result.stopped == "llm_unavailable"
