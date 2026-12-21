"""데모 예시 생성·로딩 테스트. 가짜 LLM만 쓰고 실제 호출은 없다."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from fakes_agent import GOOD, TEXT, make_deps, make_retriever, supported
from flipfact.clients.llm import FakeLLM
from flipfact.demo.build import (
    DemoGenerationError,
    GenerationEnvironment,
    estimate_cost,
    generate_example,
)
from flipfact.demo.examples import data_mismatch, load_examples, load_specs
from flipfact.demo.models import DemoSpec
from flipfact.observability.cost import BudgetGuard, CostMeter
from flipfact.service.factory import make_service_factory
from flipfact.service.ingredients import DataInfo
from flipfact.service.models import Profile

HAIKU = "claude-haiku-5-5"
INFO = DataInfo(
    snapshot="20261215", notice_no="고시 제2026-19호", effective_date="2026-03-18", ingredients=1
)
ENV = GenerationEnvironment(commit_sha="abc1234", git_dirty=False, model=HAIKU, judge_model=HAIKU)
SPEC = DemoSpec(
    id="basic",
    order=1,
    title="기본형",
    focus=["별표 2 사용한도"],
    text=TEXT,
    profile=Profile(pregnant_or_nursing=True, allergies=["메탄올"]),
)


def priced(llm: FakeLLM) -> FakeLLM:
    llm.model = HAIKU
    return llm


@pytest.fixture
def factory(tmp_path: Path):  # type: ignore[no-untyped-def]
    base = make_deps(make_retriever(tmp_path), None)
    return make_service_factory(
        base,
        llm_builder=lambda: priced(FakeLLM([GOOD])),
        judge_builder=lambda: priced(FakeLLM([supported(0, 1)])),
    )


def generate(factory, spec: DemoSpec = SPEC, meter: CostMeter | None = None):  # type: ignore[no-untyped-def]
    meter = meter or CostMeter("demo")
    return generate_example(
        spec, factory, meter, BudgetGuard(0.02), info=INFO, env=ENV, today=date(2026, 12, 21)
    )


def test_generated_example_records_the_conditions_it_was_made_under(factory) -> None:  # type: ignore[no-untyped-def]
    example = generate(factory)

    info = example.generation
    assert (info.model, info.judge_model) == (HAIKU, HAIKU)
    assert (info.commit_sha, info.git_dirty) == ("abc1234", False)
    assert (info.data_snapshot, info.notice_no) == ("20261215", "고시 제2026-19호")
    assert info.generated_on == "2026-12-21"
    assert info.cost_usd > 0 and info.llm_calls == 2
    assert info.draft_prompt == "draft_report_v3" and info.verify_prompt == "verify_claims_v1"


def test_the_example_keeps_the_input_and_marks_the_list_as_fictional(factory) -> None:  # type: ignore[no-untyped-def]
    example = generate(factory)

    assert example.request.text == TEXT
    assert example.request.profile.allergies == ["메탄올"]
    assert example.label == "예시용 가상 목록"
    assert example.report.claims and example.report.profile_notes  # 프로필이 리포트에 반영됐다


def test_cost_is_counted_per_example_when_the_meter_is_shared(tmp_path: Path) -> None:
    base = make_deps(make_retriever(tmp_path), None)
    factory = make_service_factory(
        base,
        llm_builder=lambda: priced(FakeLLM([GOOD])),
        judge_builder=lambda: priced(FakeLLM([supported(0, 1)])),
    )
    meter = CostMeter("demo")

    first = generate(factory, meter=meter)
    second = generate(factory, meter=meter)

    assert first.generation.cost_usd == pytest.approx(second.generation.cost_usd)
    assert meter.total_usd == pytest.approx(first.generation.cost_usd * 2, rel=1e-3)


def test_a_report_without_llm_explanations_is_refused(tmp_path: Path) -> None:
    base = make_deps(make_retriever(tmp_path), None)
    deterministic_only = make_service_factory(base)  # LLM 없음: 결정적 리포트만 나온다

    with pytest.raises(DemoGenerationError, match="AI 설명"):
        generate(deterministic_only)


def test_the_budget_cap_stops_generation_instead_of_saving_a_degraded_report(factory) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(DemoGenerationError, match="AI 설명"):
        generate_example(
            SPEC, factory, CostMeter("demo"), BudgetGuard(0.0000001),
            info=INFO, env=ENV, today=date(2026, 12, 21),
        )  # fmt: skip


def test_estimate_cost_sends_nothing_and_reports_typical_and_worst(tmp_path: Path) -> None:
    base = make_deps(make_retriever(tmp_path), None)

    estimate = estimate_cost(SPEC, base, model=HAIKU, judge_model=HAIKU)

    assert 0 < estimate.typical_usd < estimate.worst_usd
    assert estimate.evidence_count > 0


def test_stale_example_is_reported_when_the_data_date_differs(factory) -> None:  # type: ignore[no-untyped-def]
    example = generate(factory)
    newer = INFO.model_copy(update={"snapshot": "20270101"})
    other_notice = INFO.model_copy(update={"notice_no": "고시 제2027-1호"})

    assert data_mismatch(example, INFO) is None
    assert "20261215" in (data_mismatch(example, newer) or "")
    assert "20270101" in (data_mismatch(example, newer) or "")
    assert data_mismatch(example, other_notice) is not None
    assert data_mismatch(example, None) is None  # 현재 기준일을 모르면 비교하지 않는다


def test_examples_round_trip_through_files_in_spec_order(factory, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    example = generate(factory)
    second = generate(factory, SPEC.model_copy(update={"id": "later", "order": 2}))
    folder = tmp_path / "examples"
    folder.mkdir()
    for item in (second, example):
        (folder / f"{item.id}.json").write_text(item.model_dump_json(indent=2), encoding="utf-8")

    loaded = load_examples(folder)

    assert [e.id for e in loaded] == ["basic", "later"]
    assert loaded[0] == example


def test_specs_load_and_reject_duplicate_ids(tmp_path: Path) -> None:
    path = tmp_path / "specs.json"
    spec = json.loads(SPEC.model_dump_json())
    path.write_text(json.dumps([spec, spec], ensure_ascii=False), encoding="utf-8")

    with pytest.raises(ValueError, match="id"):
        load_specs(path)
