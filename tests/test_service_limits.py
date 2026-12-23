"""사용 한도(U2) 테스트. 시계는 가짜, LLM은 FakeLLM이다. 실제 호출 없음."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from fakes_agent import (
    GOOD,
    TEXT,
    FakeOcr,
    jpeg_bytes,
    make_deps,
    make_retriever,
    supported,
)
from flipfact import config
from flipfact.clients.llm import FakeLLM, LLMUsage
from flipfact.observability.cost import BudgetGuard, CostMeter
from flipfact.service.analysis import AnalysisService
from flipfact.service.guarded import GuardedAnalysis
from flipfact.service.limits import KST, LimitExceededError, UsageLimiter, UsageLimits
from flipfact.service.models import AnalysisRequest, InvalidRequestError, ResultEvent


class Clock:
    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current


def kst(*args: int) -> datetime:
    return datetime(*args, tzinfo=KST)


@pytest.fixture
def clock() -> Clock:
    return Clock(kst(2026, 12, 21, 12, 0))


def make_limiter(clock: Clock, **overrides: float) -> UsageLimiter:
    return UsageLimiter(UsageLimits(**overrides), now=clock)  # type: ignore[arg-type]


# --- 기본값은 승인된 숫자 -------------------------------------------------------------


def test_default_limits_are_the_approved_numbers() -> None:
    limits = UsageLimits()

    assert (limits.daily_total, limits.daily_photo) == (100, 5)
    assert (limits.session_total, limits.session_photo) == (5, 1)
    assert (limits.daily_cost_usd, limits.request_cost_usd) == (0.15, 0.05)
    assert config.SERVICE_MAX_IMAGE_BYTES == 8 * 1024 * 1024


def test_daily_cost_cap_times_a_long_month_stays_under_the_console_limit() -> None:
    """하루 상한 × 31일 < 콘솔 월 한도. 월 한도보다 앱이 먼저 결정적 모드로 내려가야 한다."""
    limits = UsageLimits()

    assert limits.daily_cost_usd * config.SERVICE_DAYS_IN_LONG_MONTH < (
        config.SERVICE_CONSOLE_MONTHLY_LIMIT_USD
    )
    assert limits.request_cost_usd <= limits.daily_cost_usd  # 요청 하나가 하루 상한을 넘지 않는다


# --- 텍스트: 한도가 차면 거부하지 않고 결정적 리포트로 내린다 ----------------------------------


def test_text_beyond_the_session_limit_degrades_to_deterministic(clock: Clock) -> None:
    limiter = make_limiter(clock)
    modes = [limiter.admit("text", "s1").mode for _ in range(6)]

    assert modes == ["full"] * 5 + ["deterministic"]
    assert limiter.admit("text", "s1").degraded_reason == "session_limit"
    assert limiter.admit("text", "s2").mode == "full"  # 다른 세션은 그대로


def test_text_beyond_the_daily_limit_degrades_for_everyone(clock: Clock) -> None:
    limiter = make_limiter(clock, daily_total=3, session_total=99)

    for i in range(3):
        assert limiter.admit("text", f"s{i}").mode == "full"
    late = limiter.admit("text", "new-session")

    assert (late.mode, late.degraded_reason) == ("deterministic", "daily_limit")


def test_deterministic_requests_are_free_and_not_counted(clock: Clock) -> None:
    limiter = make_limiter(clock, session_total=1)

    for _ in range(20):
        assert limiter.admit("text", "s", requested_mode="deterministic").mode == "deterministic"

    assert limiter.admit("text", "s").mode == "full"  # 결정적 요청은 한도를 쓰지 않았다


# --- 사진: 더 엄격하고, 차면 막는다 ---------------------------------------------------------


def test_photo_is_denied_after_one_per_session(clock: Clock) -> None:
    limiter = make_limiter(clock)
    limiter.admit("photo", "s")

    with pytest.raises(LimitExceededError) as error:
        limiter.admit("photo", "s")

    assert error.value.code == "photo_session_limit"
    assert "예시" in error.value.message  # 대신 볼 수 있는 것을 알려 준다


def test_photo_daily_limit_applies_across_sessions(clock: Clock) -> None:
    limiter = make_limiter(clock, daily_photo=3, session_photo=99)
    for i in range(3):
        limiter.admit("photo", f"s{i}")

    with pytest.raises(LimitExceededError) as error:
        limiter.admit("photo", "other")

    assert error.value.code == "photo_daily_limit"


def test_a_photo_also_counts_toward_the_total_limits(clock: Clock) -> None:
    limiter = make_limiter(clock, session_total=2)
    limiter.admit("photo", "s")
    limiter.admit("text", "s")

    assert (
        limiter.admit("text", "s").mode == "deterministic"
    )  # 사진 1 + 텍스트 1로 세션 합계 2가 찼다
    with pytest.raises(LimitExceededError):
        limiter.admit("photo", "s")  # 사진은 합계가 차면 내려가지 않고 막힌다


# --- 비용 상한 ---------------------------------------------------------------------------


def test_request_budget_is_the_per_request_cap_until_the_day_runs_low(clock: Clock) -> None:
    limiter = make_limiter(clock)
    first = limiter.admit("text", "s")
    assert first.budget_usd == pytest.approx(0.05)

    limiter.settle(first, 0.14)  # 오늘 $0.14를 썼다 (하루 상한 $0.15)
    second = limiter.admit("text", "s2")

    assert second.mode == "full" and second.budget_usd == pytest.approx(0.01)  # 남은 만큼만


def test_daily_cost_cap_degrades_text_and_denies_photo(clock: Clock) -> None:
    limiter = make_limiter(clock)
    first = limiter.admit("text", "s")
    limiter.settle(first, 1.00)

    degraded = limiter.admit("text", "s2")
    with pytest.raises(LimitExceededError) as error:
        limiter.admit("photo", "s3")

    assert (degraded.mode, degraded.degraded_reason) == ("deterministic", "daily_cost_cap")
    assert degraded.budget_usd == 0
    assert error.value.code == "photo_daily_cost_cap"


# --- 하루 경계: KST 자정 ---------------------------------------------------------------------


def test_counters_reset_at_kst_midnight_not_utc_midnight(clock: Clock) -> None:
    limiter = make_limiter(clock, daily_total=2, session_total=99)
    clock.current = kst(2026, 12, 21, 23, 59)
    limiter.admit("text", "a")
    limiter.admit("text", "b")
    assert limiter.admit("text", "c").mode == "deterministic"

    clock.current = datetime(2026, 12, 21, 23, 59, tzinfo=UTC)  # = KST 12-22 08:59, 이미 다음 날
    assert limiter.admit("text", "c").mode == "full"

    clock.current = kst(2026, 12, 22, 0, 0)
    limiter.admit("text", "d")
    limiter.admit("text", "e")
    # UTC로는 12-21 15:00 이다. UTC 자정(KST 09:00)에는 초기화되지 않아야 한다.
    clock.current = datetime(2026, 12, 22, 0, 0, tzinfo=UTC)  # = KST 12-22 09:00
    assert limiter.admit("text", "f").mode == "deterministic"


def test_spent_money_resets_with_the_day(clock: Clock) -> None:
    limiter = make_limiter(clock)
    limiter.settle(limiter.admit("text", "s"), 1.00)
    assert limiter.admit("text", "x").mode == "deterministic"

    clock.current += timedelta(days=1)

    assert limiter.admit("text", "x").mode == "full"


def test_naive_clock_is_rejected() -> None:
    with pytest.raises(ValueError, match="시간대"):
        UsageLimiter(UsageLimits(), now=lambda: datetime(2026, 12, 21, 12, 0))


# --- 환불, 동시성, 메모리 ----------------------------------------------------------------------


def test_release_refunds_the_count_when_the_request_failed_before_work(clock: Clock) -> None:
    limiter = make_limiter(clock, session_total=1)
    admission = limiter.admit("text", "s")
    limiter.release(admission)

    assert limiter.admit("text", "s").mode == "full"


def test_concurrent_admissions_never_exceed_the_daily_limit(clock: Clock) -> None:
    limiter = make_limiter(clock, daily_total=10, session_total=999)
    granted: list[str] = []
    barrier = threading.Barrier(40)

    def work(i: int) -> None:
        barrier.wait()
        granted.append(limiter.admit("text", f"s{i}").mode)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(40)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert granted.count("full") == 10 and granted.count("deterministic") == 30


def test_tracked_sessions_are_capped_and_oldest_evicted(clock: Clock, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(config, "SERVICE_MAX_TRACKED_SESSIONS", 3)
    limiter = make_limiter(clock, session_total=1, daily_total=999)
    for i in range(4):
        limiter.admit("text", f"s{i}")

    assert limiter.tracked_sessions == 3
    assert limiter.admit("text", "s0").mode == "full"  # 가장 오래된 s0는 잊혀서 다시 받는다


def test_usage_snapshot_reports_what_is_left(clock: Clock) -> None:
    limiter = make_limiter(clock)
    admission = limiter.admit("photo", "s")
    limiter.settle(admission, 0.002)

    usage = limiter.usage("s")

    assert usage.session_remaining == 4 and usage.session_photo_remaining == 0
    assert usage.daily_remaining == 99 and usage.daily_photo_remaining == 4
    assert usage.spent_usd == pytest.approx(0.002)
    assert usage.day == "2026-12-21"


# --- GuardedAnalysis: 한도 + 서비스 + 비용 기록 ---------------------------------------------------


@pytest.fixture
def retriever(tmp_path: Path):  # type: ignore[no-untyped-def]
    return make_retriever(tmp_path)


def guarded(retriever, limiter, llm, judge=None, ocr=None, spend: float = 0.0):  # type: ignore[no-untyped-def]
    """요청마다 새 CostMeter·BudgetGuard를 만들고, 서비스가 `spend`만큼 썼다고 기록하게 한다."""
    seen: dict = {}

    def factory(meter: CostMeter, guard: BudgetGuard) -> AnalysisService:
        seen["meter"], seen["guard"] = meter, guard
        if spend:
            meter.record(
                "draft_report",
                # 출력 단가 $0.5/MTok로 원하는 비용을 만든다 (입력 0: 긴 입력 단가 구간을 피한다)
                LLMUsage(
                    model="claude-haiku-5-5", input_tokens=0, output_tokens=int(spend / 0.0000005)
                ),
            )
        return AnalysisService(make_deps(retriever, llm, judge, ocr=ocr))

    return GuardedAnalysis(limiter, factory), seen


def test_guarded_runs_full_mode_within_limits_and_hands_over_the_request_budget(
    retriever, clock: Clock
) -> None:
    limiter = make_limiter(clock)
    wrapper, seen = guarded(retriever, limiter, FakeLLM([GOOD]), FakeLLM([supported(0, 1)]))

    events = list(wrapper.stream(AnalysisRequest(text=TEXT), "s1"))

    result = events[-1]
    assert isinstance(result, ResultEvent) and result.report.claims
    assert result.degraded_reason is None
    assert seen["guard"].max_usd == pytest.approx(0.05)


def test_guarded_degrades_without_calling_the_llm_and_says_so(retriever, clock: Clock) -> None:
    limiter = make_limiter(clock, session_total=1)
    limiter.admit("text", "s1")  # 한도를 이미 썼다
    llm = FakeLLM([])  # 응답이 없다: 부르면 실패
    wrapper, _ = guarded(retriever, limiter, llm)

    result = list(wrapper.stream(AnalysisRequest(text=TEXT), "s1"))[-1]

    assert isinstance(result, ResultEvent)
    assert result.degraded_reason == "session_limit"
    assert result.report.claims == [] and result.report.analysis.flagged()
    assert any("한도" in n for n in result.report.uncertainty_notes)
    assert llm.calls == []


def test_guarded_denies_photos_over_the_limit_and_never_reads_them(retriever, clock: Clock) -> None:
    limiter = make_limiter(clock, session_photo=0)
    ocr = FakeOcr()
    wrapper, _ = guarded(retriever, limiter, None, ocr=ocr)

    with pytest.raises(LimitExceededError):
        wrapper.stream(AnalysisRequest(image_bytes=jpeg_bytes()), "s1")

    assert ocr.seen_sizes == []


def test_guarded_settles_the_actual_cost_after_the_stream_ends(retriever, clock: Clock) -> None:
    limiter = make_limiter(clock)
    wrapper, _ = guarded(
        retriever, limiter, FakeLLM([GOOD]), FakeLLM([supported(0, 1)]), spend=0.03
    )

    list(wrapper.stream(AnalysisRequest(text=TEXT), "s1"))

    assert limiter.usage("s1").spent_usd == pytest.approx(0.03, rel=0.01)


def test_guarded_settles_even_if_the_consumer_stops_early(retriever, clock: Clock) -> None:
    limiter = make_limiter(clock)
    wrapper, _ = guarded(
        retriever, limiter, FakeLLM([GOOD]), FakeLLM([supported(0, 1)]), spend=0.02
    )

    stream = wrapper.stream(AnalysisRequest(text=TEXT), "s1")
    next(stream)  # 화면이 닫혀서 한 단계만 읽고 멈춘다
    stream.close()

    assert limiter.usage("s1").spent_usd == pytest.approx(0.02, rel=0.01)


def test_invalid_input_does_not_use_up_the_quota(retriever, clock: Clock) -> None:
    limiter = make_limiter(clock, session_total=1)
    wrapper, _ = guarded(retriever, limiter, None)

    with pytest.raises(InvalidRequestError):
        wrapper.stream(AnalysisRequest(), "s1")

    assert limiter.usage("s1").session_remaining == 1


def test_guarded_analyze_returns_the_report(retriever, clock: Clock) -> None:
    wrapper, _ = guarded(
        retriever, make_limiter(clock), FakeLLM([GOOD]), FakeLLM([supported(0, 1)])
    )

    report = wrapper.analyze(AnalysisRequest(text=TEXT), "s1")

    assert report.claims


# --- 세션 id가 없을 때: 세션 한도 없이 하루 전체 한도만 -------------------------------------------


def test_without_a_session_id_only_the_daily_limits_apply(clock: Clock) -> None:
    limiter = make_limiter(clock, daily_total=8, session_total=2)

    modes = [limiter.admit("text", None).mode for _ in range(10)]

    assert modes == ["full"] * 8 + ["deterministic"] * 2  # 세션 한도 2건에 걸리지 않는다
    assert limiter.admit("text", None).degraded_reason == "daily_limit"


def test_without_a_session_id_photos_are_limited_by_the_daily_photo_limit(clock: Clock) -> None:
    limiter = make_limiter(clock, daily_photo=3, session_photo=1)
    for _ in range(3):
        limiter.admit("photo", None)

    with pytest.raises(LimitExceededError) as error:
        limiter.admit("photo", None)

    assert error.value.code == "photo_daily_limit"


def test_requests_without_a_session_id_are_not_remembered_per_session(clock: Clock) -> None:
    limiter = make_limiter(clock)

    for _ in range(20):
        limiter.admit("text", None)

    assert limiter.tracked_sessions == 0


def test_release_and_usage_work_without_a_session_id(clock: Clock) -> None:
    limiter = make_limiter(clock)
    admission = limiter.admit("photo", None)
    assert limiter.usage(None).daily_photo_remaining == 4
    assert limiter.usage(None).session_remaining is None  # 세션 한도가 없다는 뜻

    limiter.release(admission)

    assert limiter.usage(None).daily_photo_remaining == 5


def test_guarded_accepts_a_missing_session_id(retriever, clock: Clock) -> None:  # type: ignore[no-untyped-def]
    llm, judge = FakeLLM([GOOD]), FakeLLM([supported(0, 1)])
    wrapper, _ = guarded(retriever, make_limiter(clock), llm, judge)

    assert wrapper.analyze(AnalysisRequest(text=TEXT), None).claims


@pytest.mark.parametrize(
    ("now", "seconds"),
    [
        (kst(2026, 12, 21, 12, 0), 12 * 3600),
        (kst(2026, 12, 21, 23, 59, 30), 30),
        (kst(2026, 12, 22, 0, 0, 0), 24 * 3600),
    ],
)
def test_seconds_until_reset_counts_to_the_next_kst_midnight(
    clock: Clock, now: datetime, seconds: int
) -> None:
    clock.current = now

    assert make_limiter(clock).seconds_until_reset() == seconds
