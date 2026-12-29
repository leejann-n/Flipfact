"""요청별 비용 기록(원장) 테스트 (Phase 07, ADR-036 후속). 시계·LLM은 가짜, 실제 호출 없음.

목적: 하루 비용 상한이 실제로 동작하는지 사후에 확인할 수 있게 한다.
원칙: 입력 내용(성분표, 사진, 세션 id, 프로필, 리포트)은 한 글자도 남기지 않는다.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

import pytest

from fakes_agent import GOOD, TEXT, FakeOcr, jpeg_bytes, make_deps, make_retriever, supported
from flipfact import config
from flipfact.clients.llm import FakeLLM, LLMUsage
from flipfact.observability.cost import BudgetExceededError, BudgetGuard, CostMeter
from flipfact.observability.ledger import (
    LedgerEntry,
    RequestLedger,
    ledger_from_setting,
    stdout_echo,
)
from flipfact.service.analysis import AnalysisService
from flipfact.service.guarded import GuardedAnalysis
from flipfact.service.limits import KST, UsageLimiter, UsageLimits
from flipfact.service.models import AnalysisRequest, ResultEvent

ALLOWED_KEYS = {
    "time",
    "request_id",
    "kind",
    "granted_mode",
    "degraded_reason",
    "outcome",
    "calls",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "budget_usd",
    "budget_blocked_calls",
    "day_spent_usd",
    "total_ms",
    "node_ms",
    "node_cost_usd",
}


def entry(**over: object) -> LedgerEntry:
    base: dict = dict(
        time="2026-12-21T12:00:00+09:00",
        request_id="abc123",
        kind="text",
        granted_mode="full",
        degraded_reason=None,
        outcome="ok",
        calls={"draft_report": 1},
        input_tokens=100,
        output_tokens=50,
        cost_usd=0.001,
        budget_usd=0.05,
        budget_blocked_calls=0,
        day_spent_usd=0.001,
    )
    base.update(over)
    return LedgerEntry(**base)


def read_lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


# --- 기록 모듈 -------------------------------------------------------------------------------


def test_record_appends_one_json_line_per_entry(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "ledger.jsonl"
    ledger = RequestLedger(path)

    ledger.record(entry(request_id="a"))
    ledger.record(entry(request_id="b"))

    rows = read_lines(path)
    assert [r["request_id"] for r in rows] == ["a", "b"]
    assert set(rows[0]) == ALLOWED_KEYS


def test_the_entry_model_rejects_unknown_fields() -> None:
    """실수로 입력 내용이 필드로 들어오는 것을 모델 단계에서 막는다."""
    with pytest.raises(ValueError):
        entry(text="정제수, 글리세린")


def test_echo_gets_the_same_line_with_a_prefix(tmp_path: Path) -> None:
    lines: list[str] = []
    ledger = RequestLedger(tmp_path / "l.jsonl", echo=lines.append)

    ledger.record(entry())

    assert len(lines) == 1 and lines[0].startswith(config.SERVICE_LEDGER_ECHO_PREFIX)
    payload = lines[0][len(config.SERVICE_LEDGER_ECHO_PREFIX) :]
    assert json.loads(payload) == read_lines(tmp_path / "l.jsonl")[0]


def test_without_a_path_nothing_is_written_but_echo_still_works(tmp_path: Path) -> None:
    lines: list[str] = []
    RequestLedger(None, echo=lines.append).record(entry())

    assert len(lines) == 1
    assert list(tmp_path.iterdir()) == []


def test_a_write_failure_never_breaks_the_request(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    directory = tmp_path / "is_a_directory"
    directory.mkdir()
    lines: list[str] = []

    with caplog.at_level(logging.WARNING):
        RequestLedger(directory, echo=lines.append).record(entry())  # 예외가 나면 안 된다

    assert "원장" in caplog.text
    assert len(lines) == 1  # 파일이 실패해도 표준 출력 기록은 남는다


def test_a_failing_echo_does_not_break_either(tmp_path: Path) -> None:
    def boom(_: str) -> None:
        raise OSError("stdout closed")

    RequestLedger(tmp_path / "l.jsonl", echo=boom).record(entry())

    assert len(read_lines(tmp_path / "l.jsonl")) == 1


def test_the_default_path_is_under_the_ignored_processed_folder() -> None:
    assert config.SERVICE_LEDGER_PATH.parts[:2] == ("data", "processed")
    gitignore = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
    assert "data/processed/*" in gitignore


# --- GuardedAnalysis에 붙였을 때 -------------------------------------------------------------


class Clock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current


@pytest.fixture
def retriever(tmp_path: Path):  # type: ignore[no-untyped-def]
    return make_retriever(tmp_path)


def make_guarded(  # type: ignore[no-untyped-def]
    retriever, ledger, limiter, *, spend: float = 0.0, block: bool = False, ocr=None
):
    """서비스가 `spend`만큼 쓴 것으로 기록하게 한다. `block`이면 비용 가드가 한 번 막는다."""

    def factory(meter: CostMeter, guard: BudgetGuard) -> AnalysisService:
        if block:
            try:
                guard.check(meter, 999.0)
            except BudgetExceededError:
                pass
        if spend and guard.max_usd > 0:  # 예산 0 = AI 없는 모드: 모델을 부르지 않으니 쓰지 않는다
            meter.record(
                "draft_report",
                LLMUsage(
                    model="claude-haiku-5-5", input_tokens=0, output_tokens=int(spend / 0.0000005)
                ),
            )
        llm, judge = FakeLLM([GOOD]), FakeLLM([supported(0, 1)])  # 요청마다 새로 만든다
        return AnalysisService(make_deps(retriever, llm, judge, ocr=ocr))

    return GuardedAnalysis(limiter, factory, ledger=ledger)


def limiter_with(**over: float) -> UsageLimiter:
    clock = Clock(datetime(2026, 12, 21, 12, 0, tzinfo=KST))
    return UsageLimiter(UsageLimits(**over), now=clock)  # type: ignore[arg-type]


def test_one_request_writes_one_entry_with_cost_and_call_counts(retriever, tmp_path: Path) -> None:
    ledger = RequestLedger(tmp_path / "l.jsonl")
    limiter = limiter_with()
    app = make_guarded(retriever, ledger, limiter, spend=0.004)

    app.run(AnalysisRequest(text=TEXT), "session-aaaa")

    (row,) = read_lines(tmp_path / "l.jsonl")
    assert set(row) == ALLOWED_KEYS
    assert (row["kind"], row["granted_mode"], row["outcome"]) == ("text", "full", "ok")
    assert row["calls"] == {"draft_report": 1}
    assert row["cost_usd"] == pytest.approx(0.004)
    assert row["budget_usd"] == pytest.approx(0.05)
    assert row["budget_blocked_calls"] == 0
    assert row["day_spent_usd"] == pytest.approx(limiter.usage(None).spent_usd)


def test_the_entry_has_no_user_input_anywhere(retriever, tmp_path: Path) -> None:
    """성분표·세션 id·프로필(알레르기)이 파일과 표준 출력 줄에 없다."""
    secret_text = "비밀성분XYZ, 정제수, 글리세린"
    secret_session = "SESSION-secret-1234"
    secret_allergy = "땅콩알레르기QQQ"
    lines: list[str] = []
    ledger = RequestLedger(tmp_path / "l.jsonl", echo=lines.append)
    app = make_guarded(retriever, ledger, limiter_with(), spend=0.001)

    app.run(
        AnalysisRequest(text=secret_text, profile={"allergies": [secret_allergy]}),  # type: ignore[arg-type]
        secret_session,
    )

    blob = (tmp_path / "l.jsonl").read_text(encoding="utf-8") + "".join(lines)
    for secret in (secret_text, "비밀성분XYZ", secret_session, secret_allergy):
        assert secret not in blob


def test_request_id_is_the_meter_run_id_and_unique(retriever, tmp_path: Path) -> None:
    ledger = RequestLedger(tmp_path / "l.jsonl")
    app = make_guarded(retriever, ledger, limiter_with(), spend=0.001)

    for _ in range(3):
        app.run(AnalysisRequest(text=TEXT), None)

    ids = [r["request_id"] for r in read_lines(tmp_path / "l.jsonl")]
    assert len(set(ids)) == 3 and all(len(i) == 12 for i in ids)


def test_the_last_day_total_matches_the_limiter_total(retriever, tmp_path: Path) -> None:
    ledger = RequestLedger(tmp_path / "l.jsonl")
    limiter = limiter_with()
    app = make_guarded(retriever, ledger, limiter, spend=0.003)

    for i in range(4):
        app.run(AnalysisRequest(text=TEXT), f"session-{i:04d}")

    rows = read_lines(tmp_path / "l.jsonl")
    assert sum(r["cost_usd"] for r in rows) == pytest.approx(limiter.usage(None).spent_usd)
    assert rows[-1]["day_spent_usd"] == pytest.approx(limiter.usage(None).spent_usd)
    totals = [r["day_spent_usd"] for r in rows]
    assert totals == sorted(totals)  # 하루 합계는 줄지 않는다


def test_the_daily_cost_cap_shows_up_in_the_ledger(retriever, tmp_path: Path) -> None:
    """상한에 닿으면 이후 요청은 비용 0·결정적 모드로 기록되고, 합계가 상한 근처에서 멈춘다."""
    ledger = RequestLedger(tmp_path / "l.jsonl")
    limiter = limiter_with(daily_cost_usd=0.10, request_cost_usd=0.05, session_total=99)
    app = make_guarded(retriever, ledger, limiter, spend=0.04)

    for i in range(6):
        app.run(AnalysisRequest(text=TEXT), f"session-{i:04d}")

    rows = read_lines(tmp_path / "l.jsonl")
    assert [r["granted_mode"] for r in rows] == ["full"] * 3 + ["deterministic"] * 3
    assert [r["degraded_reason"] for r in rows[3:]] == ["daily_cost_cap"] * 3
    assert [r["cost_usd"] for r in rows[3:]] == [0.0, 0.0, 0.0]
    assert [r["budget_usd"] for r in rows] == pytest.approx([0.05, 0.05, 0.02, 0, 0, 0])
    # 상한 $0.10 + 마지막 허가 요청 하나의 초과분(가짜가 예산을 무시하고 쓴 $0.02)까지만
    assert rows[-1]["day_spent_usd"] == pytest.approx(0.12)


def test_a_budget_guard_stop_is_counted(retriever, tmp_path: Path) -> None:
    ledger = RequestLedger(tmp_path / "l.jsonl")
    app = make_guarded(retriever, ledger, limiter_with(), block=True)

    app.run(AnalysisRequest(text=TEXT), None)

    (row,) = read_lines(tmp_path / "l.jsonl")
    assert row["budget_blocked_calls"] == 1


def test_a_deterministic_request_is_recorded_as_free(retriever, tmp_path: Path) -> None:
    ledger = RequestLedger(tmp_path / "l.jsonl")
    app = make_guarded(retriever, ledger, limiter_with())

    app.run(AnalysisRequest(text=TEXT, mode="deterministic"), None)

    (row,) = read_lines(tmp_path / "l.jsonl")
    assert (row["granted_mode"], row["cost_usd"], row["calls"]) == ("deterministic", 0.0, {})
    assert row["degraded_reason"] is None


def test_a_photo_request_is_recorded_as_photo(retriever, tmp_path: Path) -> None:
    ledger = RequestLedger(tmp_path / "l.jsonl")
    app = make_guarded(retriever, ledger, limiter_with(), spend=0.002, ocr=FakeOcr())

    app.run(AnalysisRequest(image_bytes=jpeg_bytes()), "session-photo-1")

    (row,) = read_lines(tmp_path / "l.jsonl")
    assert row["kind"] == "photo"


def test_an_exception_inside_the_service_is_recorded_as_error(tmp_path: Path) -> None:
    ledger = RequestLedger(tmp_path / "l.jsonl")

    class Exploding:
        def stream(self, request):  # type: ignore[no-untyped-def]
            raise RuntimeError("boom")
            yield  # pragma: no cover

    app = GuardedAnalysis(limiter_with(), lambda m, g: Exploding(), ledger=ledger)  # type: ignore[arg-type,return-value]

    with pytest.raises(RuntimeError):
        app.run(AnalysisRequest(text=TEXT), None)

    (row,) = read_lines(tmp_path / "l.jsonl")
    assert row["outcome"] == "error"


def test_closing_the_stream_early_is_recorded_as_aborted(retriever, tmp_path: Path) -> None:
    ledger = RequestLedger(tmp_path / "l.jsonl")
    app = make_guarded(retriever, ledger, limiter_with(), spend=0.002)

    stream = app.stream(AnalysisRequest(text=TEXT), None)
    next(stream)  # 첫 이벤트만 받고 닫는다
    stream.close()

    (row,) = read_lines(tmp_path / "l.jsonl")
    assert row["outcome"] == "aborted"
    assert row["cost_usd"] == pytest.approx(0.002)  # 쓴 비용은 중간에 닫아도 센다


def test_closing_the_stream_after_the_result_is_still_ok(retriever, tmp_path: Path) -> None:
    """결과를 받은 뒤 스트림을 닫는 것(API 응답이 끝난 뒤의 정리)은 중단이 아니다."""
    ledger = RequestLedger(tmp_path / "l.jsonl")
    app = make_guarded(retriever, ledger, limiter_with(), spend=0.002)

    stream = app.stream(AnalysisRequest(text=TEXT), None)
    for event in stream:
        if isinstance(event, ResultEvent):
            break  # 결과 이벤트에서 멈추고 닫는다
    stream.close()

    (row,) = read_lines(tmp_path / "l.jsonl")
    assert row["outcome"] == "ok"


def test_invalid_input_before_any_work_writes_nothing(retriever, tmp_path: Path) -> None:
    ledger = RequestLedger(tmp_path / "l.jsonl")
    app = make_guarded(retriever, ledger, limiter_with())

    with pytest.raises(Exception):  # noqa: B017 (InvalidRequestError 또는 검증 오류)
        app.run(AnalysisRequest(text="   "), None)

    assert not (tmp_path / "l.jsonl").exists()


def test_a_ledger_failure_does_not_change_the_result(retriever, tmp_path: Path) -> None:
    directory = tmp_path / "dir"
    directory.mkdir()
    app = make_guarded(retriever, RequestLedger(directory), limiter_with(), spend=0.001)

    result = app.run(AnalysisRequest(text=TEXT), None)

    assert result.report is not None


def test_without_a_ledger_nothing_changes(retriever) -> None:  # type: ignore[no-untyped-def]
    app = make_guarded(retriever, None, limiter_with(), spend=0.001)

    assert app.run(AnalysisRequest(text=TEXT), None).report is not None


# --- 설정값 해석 -----------------------------------------------------------------------------


def test_setting_unset_uses_the_default_path_and_stdout_echo() -> None:
    ledger = ledger_from_setting(None)

    assert ledger.path == config.SERVICE_LEDGER_PATH
    assert ledger.has_echo


def test_setting_blank_is_treated_like_unset() -> None:
    assert ledger_from_setting("  ").path == config.SERVICE_LEDGER_PATH


def test_setting_off_disables_only_the_file() -> None:
    ledger = ledger_from_setting("OFF")

    assert ledger.path is None
    assert ledger.has_echo  # 표준 출력 기록은 남는다


def test_setting_with_a_path_uses_that_path(tmp_path: Path) -> None:
    assert ledger_from_setting(str(tmp_path / "x.jsonl")).path == tmp_path / "x.jsonl"


def test_stdout_echo_prints_the_line(capsys: pytest.CaptureFixture[str]) -> None:
    stdout_echo("[ledger] {}")

    assert capsys.readouterr().out == "[ledger] {}\n"
