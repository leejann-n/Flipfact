"""AnthropicLLM: 가짜 SDK 객체로 요청 모양만 확인한다. 실제 API는 부르지 않는다."""

from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from flipfact.clients.llm import (
    AnthropicLLM,
    LargeModelNotConfirmedError,
    LLMMessage,
    LLMRefusalError,
    LLMTruncatedError,
    RealLLMBlockedError,
)


class Answer(BaseModel):
    text: str


def _response(**kwargs):  # type: ignore[no-untyped-def]
    base = {
        "content": [SimpleNamespace(type="text", text="안녕")],
        "usage": SimpleNamespace(input_tokens=11, output_tokens=7),
        "stop_reason": "end_turn",
        "parsed_output": Answer(text="ok"),
    }
    return SimpleNamespace(**{**base, **kwargs})


class _FakeSDK:
    def __init__(self, response) -> None:  # type: ignore[no-untyped-def]
        self.calls: list[dict] = []
        self.messages = SimpleNamespace(create=self._call, parse=self._call)
        self._response = response

    def _call(self, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(kwargs)
        return self._response


MSGS = [
    LLMMessage(role="system", content="규칙"),
    LLMMessage(role="user", content="질문"),
]


def test_real_client_cannot_be_built_under_pytest() -> None:
    with pytest.raises(RealLLMBlockedError):
        AnthropicLLM("claude-haiku-5-5")


def test_structured_request_shape_and_usage() -> None:
    sdk = _FakeSDK(_response())
    llm = AnthropicLLM("claude-haiku-5-5", max_output_tokens=500, client=sdk)

    result = llm.complete_structured(MSGS, Answer)

    call = sdk.calls[0]
    assert result == Answer(text="ok")
    assert call["model"] == "claude-haiku-5-5" and call["max_tokens"] == 500
    assert call["system"] == "규칙" and call["messages"] == [{"role": "user", "content": "질문"}]
    assert call["output_format"] is Answer
    assert "temperature" not in call and "thinking" not in call  # 보내면 400인 모델이 있다
    assert (llm.last_usage.input_tokens, llm.last_usage.output_tokens) == (11, 7)  # type: ignore[union-attr]


def test_complete_returns_text_blocks() -> None:
    llm = AnthropicLLM("claude-haiku-5-5", client=_FakeSDK(_response()))

    assert llm.complete(MSGS) == "안녕"


def test_refusal_and_truncation_raise_but_usage_is_kept() -> None:
    refused = AnthropicLLM("claude-haiku-5-5", client=_FakeSDK(_response(stop_reason="refusal")))
    cut = AnthropicLLM("claude-haiku-5-5", client=_FakeSDK(_response(stop_reason="max_tokens")))

    with pytest.raises(LLMRefusalError):
        refused.complete_structured(MSGS, Answer)
    with pytest.raises(LLMTruncatedError):
        cut.complete_structured(MSGS, Answer)

    assert refused.last_usage is not None and cut.last_usage is not None  # 과금된 호출은 기록


def test_factory_refuses_unimplemented_provider_and_blocks_real_client_in_tests() -> None:
    from flipfact.clients.llm_factory import build_real_llm
    from flipfact.config import Settings

    with pytest.raises(NotImplementedError, match="openai"):
        build_real_llm("m", max_output_tokens=10, settings=Settings(llm_provider="openai"))
    with pytest.raises(RealLLMBlockedError):
        build_real_llm("claude-haiku-5-5", max_output_tokens=10, settings=Settings())


def test_large_model_needs_explicit_confirmation_on_every_path() -> None:
    from flipfact.clients.llm_factory import build_real_llm
    from flipfact.config import Settings

    with pytest.raises(LargeModelNotConfirmedError):
        AnthropicLLM("claude-sonnet-5-5", client=_FakeSDK(_response()))
    with pytest.raises(LargeModelNotConfirmedError):
        build_real_llm("claude-sonnet-5-5", max_output_tokens=10, settings=Settings())
    AnthropicLLM("claude-sonnet-5-5", client=_FakeSDK(_response()), confirm_large_model=True)
    AnthropicLLM("claude-haiku-5-5", client=_FakeSDK(_response()))  # 기본 모델은 승인이 필요 없다


def test_default_models_come_from_config_not_from_a_second_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from flipfact import config

    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_JUDGE_MODEL", raising=False)
    settings = config.Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.llm_model == settings.llm_judge_model == config.DEV_LLM_MODEL
