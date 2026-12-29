"""LLM 도구 호출: 가짜 SDK와 FakeLLM으로 요청 모양·결과 해석·비용 계측만 확인한다."""

from types import SimpleNamespace

import pytest

from flipfact.clients.llm import (
    AnthropicLLM,
    FakeLLM,
    LLMMessage,
    LLMTruncatedError,
    ToolCall,
    ToolSpec,
)
from flipfact.observability.cost import BudgetExceededError, BudgetGuard, CostMeter, MeteredLLM

MSGS = [LLMMessage(role="system", content="규칙"), LLMMessage(role="user", content="질문")]
TOOLS = [
    ToolSpec(
        name="check_recall",
        description="회수 이력 조회",
        parameters={
            "type": "object",
            "properties": {"product_name": {"type": "string"}},
            "required": ["product_name"],
            "additionalProperties": False,
        },
    )
]


class _SDK:
    def __init__(self, content, stop_reason) -> None:  # type: ignore[no-untyped-def]
        self.calls: list[dict] = []
        self._response = SimpleNamespace(
            content=content,
            stop_reason=stop_reason,
            usage=SimpleNamespace(input_tokens=11, output_tokens=7),
        )
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(kwargs)
        return self._response


def _use(name: str, **arguments: str) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", name=name, input=arguments)


def _llm(sdk: _SDK) -> AnthropicLLM:
    return AnthropicLLM("claude-haiku-5-5", client=sdk)


def test_request_sends_strict_tools_and_returns_the_first_call() -> None:
    sdk = _SDK([_use("check_recall", product_name="가"), _use("other")], "tool_use")
    llm = _llm(sdk)
    assert llm.choose_tool(MSGS, TOOLS) == ToolCall(
        name="check_recall", arguments={"product_name": "가"}
    )
    (call,) = sdk.calls
    assert call["system"] == "규칙"
    assert call["tools"] == [
        {
            "name": "check_recall",
            "description": "회수 이력 조회",
            "strict": True,
            "input_schema": TOOLS[0].parameters,
        }
    ]
    assert "tool_choice" not in call
    assert llm.last_usage and llm.last_usage.output_tokens == 7


def test_an_answer_without_a_tool_is_none() -> None:
    sdk = _SDK([SimpleNamespace(type="text", text="모름")], "end_turn")
    assert _llm(sdk).choose_tool(MSGS, TOOLS) is None


@pytest.mark.parametrize("stop_reason", ["max_tokens", "schema_enforcement_failed"])
def test_an_unfinished_response_runs_no_tool(stop_reason: str) -> None:
    sdk = _SDK([_use("check_recall", product_name="가")], stop_reason)
    with pytest.raises(LLMTruncatedError):
        _llm(sdk).choose_tool(MSGS, TOOLS)


def test_fake_llm_returns_prepared_calls_and_records_the_tool_names() -> None:
    llm = FakeLLM([ToolCall(name="check_recall", arguments={}), "도구 없음"])
    assert llm.choose_tool(MSGS, TOOLS) == ToolCall(name="check_recall", arguments={})
    assert llm.choose_tool(MSGS, TOOLS) is None
    assert llm.calls[0].kind == "choose_tool" and llm.calls[0].tool_names == ("check_recall",)


def test_metered_tool_calls_are_recorded_and_capped() -> None:
    meter = CostMeter("run")
    fake = FakeLLM(["x"])
    fake.model = "claude-haiku-5-5"
    MeteredLLM(fake, meter, BudgetGuard(1.0)).choose_tool(MSGS, TOOLS)
    assert len(meter.records) == 1

    with pytest.raises(BudgetExceededError):
        MeteredLLM(fake, meter, BudgetGuard(0.0)).choose_tool(MSGS, TOOLS)
