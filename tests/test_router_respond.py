"""세 구조가 같이 쓰는 응답 계층: 가드, 근거, 회수 조회. LLM을 쓰지 않는다."""

from datetime import date
from pathlib import Path

import pytest

from fakes_agent import TEXT, make_deps, make_retriever
from flipfact.ingest.recalls import RecallRecord
from flipfact.router.intents import INTENTS
from flipfact.router.models import Route, RouteContext
from flipfact.router.respond import Assistant
from flipfact.service.analysis import AnalysisService
from flipfact.service.models import AnalysisRequest
from flipfact.service.qa import DialogState

RECORD = RecallRecord(
    source_id="RC-1",
    company="가나상사",
    item_name="맑은수분크림",
    reason="사유",
    command_date="20261001",
    open_end_date="20271001",
    make_no="",
    note="",
)


def routed(route: Route, seen: list[RouteContext] | None = None):  # type: ignore[no-untyped-def]
    def router(text: str, context: RouteContext) -> Route:
        if seen is not None:
            seen.append(context)
        return route

    return router


@pytest.fixture
def assistant(tmp_path: Path) -> Assistant:
    service = AnalysisService(make_deps(make_retriever(tmp_path), None))
    return Assistant(service, [RECORD], snapshot="20261229", today=lambda: date(2026, 12, 29))


def analysed(assistant: Assistant) -> DialogState:
    report = assistant.service.analyze(AnalysisRequest(text=TEXT, mode="deterministic"))
    return DialogState(analysis=report.analysis)


@pytest.mark.parametrize("intent", INTENTS)
def test_medical_question_gets_the_fixed_notice_on_every_route(assistant, intent) -> None:  # type: ignore[no-untyped-def]
    reply = assistant.respond(routed(Route(intent=intent)), "임신 중인데 괜찮아?", DialogState())
    assert reply.intent == intent
    assert reply.medical_notice and "임신" in reply.medical_notice


def test_router_sees_the_previous_analysis_and_focus(assistant) -> None:  # type: ignore[no-untyped-def]
    state, seen = analysed(assistant), []
    state.focus = ["메탄올"]
    assistant.respond(routed(Route(intent="qa"), seen), "그거 뭐야", state)
    assert seen[0].ingredients == ["정제수", "페녹시에탄올", "메탄올"]
    assert seen[0].flagged == ["페녹시에탄올", "메탄올"]
    assert seen[0].focus == ["메탄올"]


def test_qa_uses_the_names_the_router_resolved_when_the_text_names_none(assistant) -> None:  # type: ignore[no-untyped-def]
    route = Route(intent="qa", ingredients=["메탄올", "없는성분"])
    reply = assistant.respond(routed(route), "안 된다던 건 왜야", analysed(assistant))
    assert reply.qa and [i.name for i in reply.qa.ingredients] == ["메탄올"]


def test_a_name_in_the_text_wins_over_the_router(assistant) -> None:  # type: ignore[no-untyped-def]
    route = Route(intent="qa", ingredients=["메탄올"])
    reply = assistant.respond(routed(route), "페녹시에탄올 알려줘", analysed(assistant))
    assert reply.qa and [i.name for i in reply.qa.ingredients] == ["페녹시에탄올"]


def test_recall_looks_up_the_product_name(assistant) -> None:  # type: ignore[no-untyped-def]
    route = Route(intent="recall", product_name="맑은 수분크림")
    reply = assistant.respond(routed(route), "맑은 수분크림 회수된 적 있어?", DialogState())
    assert reply.recall and reply.recall.candidates[0].record.source_id == "RC-1"
    assert reply.message == reply.recall.message


def test_recall_without_a_name_asks_for_it(assistant) -> None:  # type: ignore[no-untyped-def]
    reply = assistant.respond(routed(Route(intent="recall")), "회수된 거야?", DialogState())
    assert reply.recall is None and "제품 이름" in reply.message


def test_other_intents_only_say_where_to_go(assistant) -> None:  # type: ignore[no-untyped-def]
    reply = assistant.respond(routed(Route(intent="unsupported")), "가격 알려줘", DialogState())
    assert reply.qa is None and reply.recall is None and reply.message
