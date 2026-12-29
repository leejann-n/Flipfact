"""LLM을 쓰는 두 구조(A supervisor, B 단일 에이전트)의 테스트. FakeLLM만 쓴다."""

import pytest

from flipfact.clients.llm import FakeLLM, ToolCall
from flipfact.observability.cost import BudgetGuard, CostMeter, MeteredLLM
from flipfact.router.intents import DESCRIPTIONS, INTENTS
from flipfact.router.models import Route, RouteContext
from flipfact.router.single import TOOLS, build_single_agent
from flipfact.router.supervisor import build_supervisor

CONTEXT = RouteContext(ingredients=["정제수", "메탄올"], flagged=["메탄올"], focus=["메탄올"])


@pytest.mark.parametrize("intent", ["analyze", "compare", "routine", "unsupported"])
def test_supervisor_calls_the_model_once_when_no_argument_is_needed(intent: str) -> None:
    llm = FakeLLM([{"intent": intent}])
    assert build_supervisor(llm)("발화", RouteContext()) == Route(intent=intent)
    assert len(llm.calls) == 1


def test_supervisor_sends_recall_to_its_sub_agent() -> None:
    llm = FakeLLM([{"intent": "recall"}, {"product_name": "맑은 크림"}])
    route = build_supervisor(llm)("맑은 크림 회수됐어?", RouteContext())
    assert route == Route(intent="recall", product_name="맑은 크림")


def test_qa_sub_agent_sees_the_previous_analysis() -> None:
    llm = FakeLLM([{"intent": "qa"}, {"ingredients": ["메탄올"]}])
    route = build_supervisor(llm)("그거 왜 안 돼?", CONTEXT)
    assert route == Route(intent="qa", ingredients=["메탄올"])
    user = llm.calls[1].messages[-1].content
    assert "방금 답한 성분: 메탄올" in user and "그거 왜 안 돼?" in user


def test_supervisor_prompt_carries_the_same_intent_descriptions() -> None:
    llm = FakeLLM([{"intent": "analyze"}])
    build_supervisor(llm)("발화", RouteContext())
    system = llm.calls[0].messages[0].content
    assert all(f"{i}: {DESCRIPTIONS[i]}" in system for i in INTENTS)


@pytest.mark.parametrize(
    ("response", "route"),
    [
        (ToolCall(name="analyze_label", arguments={}), Route(intent="analyze")),
        (ToolCall(name="compare_labels", arguments={}), Route(intent="compare")),
        (ToolCall(name="check_routine", arguments={}), Route(intent="routine")),
        (
            ToolCall(name="check_recall", arguments={"product_name": "맑은 크림"}),
            Route(intent="recall", product_name="맑은 크림"),
        ),
        (
            ToolCall(name="answer_question", arguments={"ingredients": ["메탄올"]}),
            Route(intent="qa", ingredients=["메탄올"]),
        ),
        ("도구를 고르지 않음", Route(intent="unsupported")),
    ],
)
def test_single_agent_route_is_the_first_tool(response, route: Route) -> None:  # type: ignore[no-untyped-def]
    llm = FakeLLM([response])
    assert build_single_agent(llm)("발화", CONTEXT) == route
    assert len(llm.calls) == 1


def test_single_agent_tools_are_strict_schemas_for_five_intents() -> None:
    assert len(TOOLS) == 5
    for tool in TOOLS:
        assert tool.parameters["additionalProperties"] is False
        assert set(tool.parameters["required"]) == set(tool.parameters["properties"])


def test_calls_are_metered_per_step() -> None:
    fake = FakeLLM([{"intent": "recall"}, {"product_name": "가"}])
    fake.model = "claude-haiku-5-5"
    meter = CostMeter("run")
    build_supervisor(MeteredLLM(fake, meter, BudgetGuard(1.0)))("발화", RouteContext())
    assert [r.node for r in meter.records] == ["supervisor", "recall_agent"]
