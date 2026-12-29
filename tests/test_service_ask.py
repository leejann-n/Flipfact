"""'물어보기' 서비스: 의료 안내, 한도와 원장, 규칙 라우터로 내려가기.

가짜 LLM만 쓴다.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from fakes_agent import TEXT, make_deps, make_retriever
from flipfact.clients.llm import FakeLLM, LLMUnavailableError
from flipfact.ingest.recalls import RecallRecord
from flipfact.observability.ledger import LedgerEntry, RequestLedger
from flipfact.service.analysis import AnalysisService
from flipfact.service.ask import ASK_MEDICAL_NOTICE, FALLBACK_NOTICE, AskService
from flipfact.service.limits import KST, UsageLimiter, UsageLimits
from flipfact.service.models import InvalidRequestError
from flipfact.service.recall import RecallLookup

HAIKU = "claude-haiku-5-5"


class Ledger(RequestLedger):
    def __init__(self) -> None:
        super().__init__()
        self.entries: list[LedgerEntry] = []

    def record(self, entry: LedgerEntry) -> None:
        self.entries.append(entry)


def record(name: str, open_end: str = "20270101") -> RecallRecord:
    return RecallRecord(
        source_id=f"RC-{name}",
        company="가상업체",
        item_name=name,
        reason="가상 사유",
        command_date="20260101",
        open_end_date=open_end,
        make_no="1",
        note="",
    )


class Llm(FakeLLM):
    """가짜 LLM에 단가를 아는 모델 이름과 사용량을 붙인다."""

    def __init__(self, responses) -> None:  # type: ignore[no-untyped-def]
        super().__init__(responses)
        self.model = HAIKU


def make(
    tmp_path: Path,
    responses=None,  # type: ignore[no-untyped-def]
    *,
    limits: UsageLimits | None = None,
    llm: object | None = None,
):
    fake = llm if llm is not None else (Llm(responses) if responses is not None else None)
    service = AnalysisService(make_deps(make_retriever(tmp_path), None))
    limiter = UsageLimiter(limits, now=lambda: datetime(2026, 12, 21, 12, tzinfo=KST))
    ledger = Ledger()
    recalls = RecallLookup(
        [record("가상 크림")], "20261201", today=lambda: datetime(2026, 12, 21).date()
    )
    ask = AskService(
        service,
        recalls,
        limiter,
        llm_builder=(lambda: fake) if fake is not None else None,
        ledger=ledger,
    )
    return ask, limiter, ledger, fake


def test_llm_router_answers_with_the_general_medical_notice(tmp_path: Path) -> None:
    ask, limiter, ledger, fake = make(tmp_path, [{"intent": "compare"}])

    result = ask.ask("두 개 중에 뭐가 달라", session_id="s" * 8)

    assert result.reply.intent == "compare" and result.fallback_reason is None
    assert result.reply.medical_notice == ASK_MEDICAL_NOTICE
    assert len(fake.calls) == 1
    assert limiter.usage(None).spent_usd > 0
    (entry,) = ledger.entries
    assert entry.kind == "ask" and entry.calls == {"supervisor": 1} and entry.cost_usd > 0
    assert "뭐가 달라" not in entry.model_dump_json()  # 질문은 원장에 남기지 않는다


def test_guarded_questions_keep_the_fixed_guard_notice(tmp_path: Path) -> None:
    ask, *_ = make(tmp_path, [{"intent": "unsupported"}])

    notice = ask.ask("임신 중인데 써도 되나", session_id=None).reply.medical_notice

    assert notice != ASK_MEDICAL_NOTICE and "임신·수유 중 사용 가능 여부" in notice


def test_every_route_carries_a_medical_notice(tmp_path: Path) -> None:
    ask, *_ = make(
        tmp_path,
        [
            {"intent": "recall"},
            {"product_name": "가상 크림"},
            {"intent": "qa"},
            {"ingredients": []},
            {"intent": "analyze"},
        ],
    )
    for question in ["가상 크림 회수됐어?", "그건 뭐야", "분석해 줘"]:
        assert ask.ask(question, session_id=None).reply.medical_notice == ASK_MEDICAL_NOTICE


def test_without_a_key_the_rule_router_answers_and_says_so(tmp_path: Path) -> None:
    ask, limiter, ledger, _ = make(tmp_path)

    result = ask.ask("가상 크림 회수 이력 있어?", session_id=None)

    assert result.fallback_reason == "no_key" and result.fallback_notice == FALLBACK_NOTICE
    assert result.reply.intent == "recall" and result.reply.recall is not None
    assert result.reply.medical_notice == ASK_MEDICAL_NOTICE
    assert limiter.usage(None).spent_usd == 0
    assert ledger.entries[0].granted_mode == "deterministic" and ledger.entries[0].calls == {}


def test_the_daily_cost_cap_stops_llm_calls(tmp_path: Path) -> None:
    ask, _, ledger, fake = make(tmp_path, [{"intent": "qa"}], limits=UsageLimits(daily_cost_usd=0))

    result = ask.ask("비교해 줘", session_id=None)

    assert result.fallback_reason == "daily_cost_cap" and fake.calls == []
    assert ledger.entries[0].degraded_reason == "daily_cost_cap"


def test_ask_limits_are_separate_from_the_analysis_counts(tmp_path: Path) -> None:
    limits = UsageLimits(session_ask=1)
    ask, limiter, _, fake = make(tmp_path, [{"intent": "compare"}] * 3, limits=limits)
    before = limiter.usage("s" * 8)

    first = ask.ask("비교해 줘", session_id="s" * 8)
    second = ask.ask("비교해 줘", session_id="s" * 8)

    assert first.fallback_reason is None and second.fallback_reason == "ask_session_limit"
    assert len(fake.calls) == 1
    after = limiter.usage("s" * 8)
    assert (after.daily_remaining, after.session_remaining) == (
        before.daily_remaining,
        before.session_remaining,
    )


def test_a_failing_llm_falls_back_to_the_rules(tmp_path: Path) -> None:
    class Down(Llm):
        def complete_structured(self, messages, schema):  # type: ignore[no-untyped-def]
            raise LLMUnavailableError("연결 실패")

    ask, *_ = make(tmp_path, llm=Down([]))

    result = ask.ask("두 제품 비교해 줘", session_id=None)

    assert result.fallback_reason == "router_failed" and result.reply.intent == "compare"
    assert result.fallback_notice == FALLBACK_NOTICE


def test_the_request_budget_blocks_the_call_before_it_is_made(tmp_path: Path) -> None:
    limits = UsageLimits(request_cost_usd=1e-9)
    ask, _, ledger, fake = make(tmp_path, [{"intent": "qa"}], limits=limits)

    result = ask.ask("비교해 줘", session_id=None)

    assert result.fallback_reason == "router_failed" and fake.calls == []
    assert ledger.entries[0].budget_blocked_calls == 1


def test_follow_up_questions_use_the_previous_label_and_focus(tmp_path: Path) -> None:
    ask, *_ = make(tmp_path)

    first = ask.ask("페녹시에탄올 한도가 뭐야", label_text=TEXT, session_id=None)
    second = ask.ask("그 성분 왜 주의해", label_text=TEXT, focus=first.focus, session_id=None)

    assert first.focus == ["페녹시에탄올"]
    assert [a.name for a in second.reply.qa.ingredients] == ["페녹시에탄올"]


@pytest.mark.parametrize("question", ["", "  ", "가" * 5001])
def test_bad_input_is_rejected_without_using_a_slot(tmp_path: Path, question: str) -> None:
    ask, limiter, ledger, _ = make(tmp_path, [{"intent": "qa"}])

    with pytest.raises(InvalidRequestError):
        ask.ask(question, session_id="s" * 8)

    assert ledger.entries == [] and limiter.usage(None).spent_usd == 0


def test_recall_lookup_reports_only_history_still_open() -> None:
    lookup = RecallLookup(
        [record("가상 크림"), record("가상 토너", open_end="20260101")],
        "20261201",
        today=lambda: datetime(2026, 12, 21).date(),
    )

    view = lookup.lookup("가상 크림")

    assert (view.total, view.open_count, view.snapshot) == (2, 1, "20261201")
    assert [c.record.item_name for c in view.result.candidates] == ["가상 크림"]
    assert lookup.lookup("").result is None
    assert RecallLookup([], "").lookup("가상 크림").available is False


def test_follow_up_works_without_a_previous_label(tmp_path: Path) -> None:
    """분석 없이 물어보기만 쓴 경우. 방금 답한 성분을 '그 성분'으로 가리킬 수 있어야 한다."""
    ask, *_ = make(tmp_path)

    first = ask.ask("페녹시에탄올 써도 돼", session_id=None)
    second = ask.ask("그 성분 사용 한도가 뭐야", focus=first.focus, session_id=None)

    assert second.reply.qa is not None
    assert [a.name for a in second.reply.qa.ingredients] == ["페녹시에탄올"]
    assert second.focus == ["페녹시에탄올"]


def test_the_ask_ledger_keeps_the_router_time_and_cost(tmp_path: Path) -> None:
    now = [0.0]

    class Slow(Llm):
        def complete_structured(self, messages, schema):  # type: ignore[no-untyped-def]
            now[0] += 1.5
            return super().complete_structured(messages, schema)

    ask, _, ledger, _ = make(tmp_path, llm=Slow([{"intent": "compare"}]))
    ask._clock = lambda: now[0]

    ask.ask("두 개 중에 뭐가 달라", session_id="s" * 8)

    (entry,) = ledger.entries
    assert entry.node_ms == {"supervisor": 1500} and entry.total_ms == 1500
    assert entry.node_cost_usd == {"supervisor": pytest.approx(entry.cost_usd)}


def test_without_a_key_the_ask_ledger_has_no_router_time(tmp_path: Path) -> None:
    ask, _, ledger, _ = make(tmp_path)

    ask.ask("두 개 중에 뭐가 달라", session_id="s" * 8)

    (entry,) = ledger.entries
    assert entry.node_ms == {} and entry.total_ms is not None
