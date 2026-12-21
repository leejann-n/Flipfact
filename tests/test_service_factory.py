"""서비스 조립(요청마다 새 클라이언트, 비용 계측) 테스트. 가짜 LLM·비전만 쓴다."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from fakes_agent import GOOD, TEXT, jpeg_bytes, make_deps, make_retriever, supported
from flipfact.clients.llm import FakeLLM
from flipfact.clients.vision_llm import FakeVision
from flipfact.observability.cost import BudgetGuard, CostMeter
from flipfact.service.factory import make_service_factory
from flipfact.service.models import AnalysisRequest, InvalidRequestError, ResultEvent

HAIKU = "claude-haiku-5-5"  # 단가표에 있는 모델이라 FakeLLM 사용량에도 비용이 붙는다


def priced(llm: FakeLLM) -> FakeLLM:
    llm.model = HAIKU
    return llm


@pytest.fixture
def base(tmp_path: Path):  # type: ignore[no-untyped-def]
    return make_deps(make_retriever(tmp_path), None)


def run(factory, request: AnalysisRequest, budget: float = 0.05):  # type: ignore[no-untyped-def]
    meter = CostMeter("t")
    events = list(factory(meter, BudgetGuard(budget)).stream(request))
    return meter, events[-1]


def test_each_request_gets_new_clients_so_usage_is_never_shared(base) -> None:  # type: ignore[no-untyped-def]
    made: list[FakeLLM] = []

    def build_llm() -> FakeLLM:
        made.append(priced(FakeLLM([GOOD])))
        return made[-1]

    factory = make_service_factory(
        base, llm_builder=build_llm, judge_builder=lambda: priced(FakeLLM([supported(0, 1)]))
    )

    run(factory, AnalysisRequest(text=TEXT))
    run(factory, AnalysisRequest(text=TEXT))

    assert len(made) == 2 and made[0] is not made[1]  # 마지막 사용량(last_usage)을 공유하지 않는다


def test_llm_calls_are_metered_per_node(base) -> None:  # type: ignore[no-untyped-def]
    factory = make_service_factory(
        base,
        llm_builder=lambda: priced(FakeLLM([GOOD])),
        judge_builder=lambda: priced(FakeLLM([supported(0, 1)])),
    )

    meter, result = run(factory, AnalysisRequest(text=TEXT))

    assert isinstance(result, ResultEvent) and result.report.claims
    assert [r.node for r in meter.records] == ["draft_report", "verify"]
    assert meter.total_usd > 0


def test_request_budget_stops_the_llm_and_the_report_degrades(base) -> None:  # type: ignore[no-untyped-def]
    factory = make_service_factory(
        base,
        llm_builder=lambda: priced(FakeLLM([GOOD])),
        judge_builder=lambda: priced(FakeLLM([supported(0, 1)])),
    )

    meter, result = run(factory, AnalysisRequest(text=TEXT), budget=0.0000001)

    assert isinstance(result, ResultEvent)
    assert meter.records == []  # 호출하지 않고 멈췄다
    assert any("BudgetExceededError" in n for n in result.report.uncertainty_notes)
    assert result.report.analysis.flagged()  # 결정적 섹션은 그대로 나온다


def test_photo_reading_is_metered_as_the_ocr_node(base) -> None:  # type: ignore[no-untyped-def]
    factory = make_service_factory(
        base,
        llm_builder=lambda: priced(FakeLLM([GOOD])),
        judge_builder=lambda: priced(FakeLLM([supported(0, 1)])),
        vision_builder=lambda: FakeVision([TEXT], model=HAIKU),
    )

    meter, result = run(factory, AnalysisRequest(image_bytes=jpeg_bytes((300, 200))))

    assert isinstance(result, ResultEvent) and result.report.analysis.flagged()
    assert [r.node for r in meter.records][0] == "ocr"


def test_without_builders_the_service_is_deterministic_and_has_no_photo(base) -> None:  # type: ignore[no-untyped-def]
    factory = make_service_factory(base)

    _, result = run(factory, AnalysisRequest(text=TEXT))
    with pytest.raises(InvalidRequestError) as error:
        run(factory, AnalysisRequest(image_bytes=jpeg_bytes()))

    assert isinstance(result, ResultEvent) and result.report.claims == []
    assert error.value.code == "photo_unavailable"


def test_user_input_logs_are_forced_off_in_the_web_service(base, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    logging_base = replace(
        base, guard_log_path=tmp_path / "g.jsonl", verify_log_path=tmp_path / "v.jsonl"
    )
    factory = make_service_factory(logging_base, llm_builder=lambda: priced(FakeLLM([GOOD])))

    run(factory, AnalysisRequest(text=TEXT, question="아토피가 있어요"))

    assert not (tmp_path / "g.jsonl").exists() and not (tmp_path / "v.jsonl").exists()
