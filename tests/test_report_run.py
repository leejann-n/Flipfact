# ruff: noqa: E501  (한국어 설명 줄 길이)
"""report 러너: 실행 기록 만들기, dry-run 추정, 이어 돌리기, 예산 중단. LLM은 가짜뿐이다."""

from pathlib import Path

import pytest

from flipfact.agent.graph import AgentDeps
from flipfact.eval.report_cases import ReportCase
from flipfact.eval.report_run import (
    EchoLLM,
    estimate_cases,
    load_records,
    run_cases,
)
from flipfact.eval.report_score import score_case
from flipfact.normalize.models import MatchResult
from flipfact.observability.cost import BudgetGuard, CostMeter, MeteredLLM
from flipfact.regulation.checker import RuleChecker
from flipfact.regulation.index import RuleRecord


def rule(rule_id: str, annex: int, name: str, limit: str | None = None) -> RuleRecord:
    return RuleRecord(
        id=rule_id,
        source_id=f"고시 별표 {annex} #{rule_id}",
        law_name="규정",
        notice_no="n",
        effective_date="2026-03-18",
        annex=annex,
        category="보존제" if annex == 2 else "",
        seq=1,
        name=name,
        limit_raw=limit,
    )


class Normalizer:
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        return MatchResult(raw=raw, ingredient_id=None, stage="none", score=0.0)


def deps(llm=None, judge=None, log: Path | None = None) -> AgentDeps:  # type: ignore[no-untyped-def]
    return AgentDeps(
        normalizer=Normalizer(),
        checker=RuleChecker([rule("a", 2, "페녹시에탄올", "1.0%"), rule("b", 1, "메탄올")]),
        llm=llm,
        judge_llm=judge,
        verify_log_path=log,
    )


def case(
    number: int, text: str = "정제수, 페녹시에탄올, 메탄올", question: str | None = None
) -> ReportCase:
    return ReportCase(
        id=f"dev-{number:03d}",
        kind="confirmed",
        ingredients_text=text,
        question=question,
        expected_guard=bool(question),
        expected_tokens=[],
    )


def test_run_records_every_attempt_and_the_final_report(tmp_path: Path) -> None:
    echo = EchoLLM()
    records = run_cases(deps(echo, echo), [case(1)], tmp_path)

    [record] = records
    assert record.case_id == "dev-001" and record.llm_failed is False
    assert len(record.attempts) == 1 and len(record.attempts[0]) == 2
    assert [c.origin for c in record.final_claims] == ["llm", "llm"]
    assert score_case(case(1), record).covered_first_draft == 2
    assert (tmp_path / "verify_log.jsonl").exists()


def test_medical_cases_skip_the_llm_and_record_the_guard(tmp_path: Path) -> None:
    echo = EchoLLM()
    [record] = run_cases(deps(echo, echo), [case(1, question="임신 중인데 써도 되나요?")], tmp_path)

    assert record.guard_medical is True and record.attempts == [] and echo.calls == 0


def test_records_are_appended_and_completed_cases_are_not_called_again(tmp_path: Path) -> None:
    first = EchoLLM()
    run_cases(deps(first, first), [case(1)], tmp_path)
    again = EchoLLM()

    records = run_cases(deps(again, again), [case(1), case(2)], tmp_path)

    assert [r.case_id for r in records] == ["dev-001", "dev-002"]
    assert again.calls == 2  # dev-002의 초안 1 + 검증 1. dev-001은 다시 부르지 않는다
    assert [r.case_id for r in load_records(tmp_path)] == ["dev-001", "dev-002"]


def test_cost_is_attributed_to_each_case(tmp_path: Path) -> None:
    meter = CostMeter("run")
    echo = EchoLLM(model="claude-haiku-5-5")
    llm = MeteredLLM(echo, meter, BudgetGuard(1.0), "draft_report")

    records = run_cases(deps(llm, llm), [case(1), case(2)], tmp_path, meter=meter)

    assert all(r.cost_usd > 0 for r in records)
    assert sum(r.cost_usd for r in records) == pytest.approx(meter.total_usd)


def test_run_stops_at_the_first_failed_call_and_does_not_record_it(tmp_path: Path) -> None:
    """예산 초과로 실패한 케이스는 결과가 아니다. 남기지 않아야 이어 돌릴 때 다시 실행된다."""
    meter = CostMeter("run")
    echo = EchoLLM(model="claude-haiku-5-5")
    llm = MeteredLLM(echo, meter, BudgetGuard(0.0), "draft_report")

    with pytest.raises(RuntimeError, match="dev-001"):
        run_cases(deps(llm, llm), [case(1), case(2)], tmp_path, meter=meter)

    assert load_records(tmp_path) == [] and echo.calls == 0


def test_estimate_skips_cases_that_will_not_call_the_llm() -> None:
    estimate = estimate_cases(
        deps(),
        [case(1), case(2, question="임신 중인데 써도 되나요?"), case(3, text="정제수")],
        draft_model="claude-haiku-5-5",
        judge_model="claude-haiku-5-5",
    )

    assert estimate.cases == 3 and estimate.llm_cases == 1
    assert 0 < estimate.typical_usd < estimate.worst_usd
    assert estimate.draft_input_tokens > 0


def test_echo_llm_output_passes_the_deterministic_checks(tmp_path: Path) -> None:
    """가짜 실행은 배관 점검용이다. 근거를 그대로 옮긴 문장이 D 검사에서 걸리면 배관이 아니라 채점이 틀린 것이다."""
    echo = EchoLLM()
    [record] = run_cases(deps(echo, echo), [case(1)], tmp_path)

    score = score_case(case(1), record)

    assert score.first_draft_codes == {} and score.final_audit_codes == {}
