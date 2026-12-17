"""비전 LLM 클라이언트. 실제 API는 부르지 않고 가짜 SDK 객체로 요청 모양을 검증한다."""

import base64
import io
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from flipfact.clients.llm import (
    LargeModelNotConfirmedError,
    LLMRefusalError,
    LLMTruncatedError,
    RealLLMBlockedError,
)
from flipfact.clients.vision_llm import (
    AnthropicVision,
    FakeVision,
    MeteredVision,
    OpenAIVision,
    anthropic_image_tokens,
    openai_image_tokens,
)
from flipfact.observability.cost import BudgetExceededError, BudgetGuard, CostMeter

HAIKU = "claude-haiku-5-5"


def jpeg(width: int = 56, height: int = 28) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(buffer, format="JPEG")
    return buffer.getvalue()


class Recorder:
    """`create(**kwargs)`를 기록하고 정해 둔 응답을 돌려주는 가짜 SDK 리소스."""

    def __init__(self, response: Any) -> None:
        self.response = response
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.response


def anthropic_response(text: str, stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=100, output_tokens=20),
    )


def openai_response(
    text: str, status: str = "completed", refusal: str | None = None
) -> SimpleNamespace:
    part = (
        SimpleNamespace(type="refusal", refusal=refusal)
        if refusal
        else SimpleNamespace(type="output_text", text=text)
    )
    return SimpleNamespace(
        output=[SimpleNamespace(type="message", content=[part])],
        output_text="" if refusal else text,
        status=status,
        usage=SimpleNamespace(input_tokens=200, output_tokens=30),
    )


def test_anthropic_sends_the_image_before_the_prompt_and_records_usage() -> None:
    messages = Recorder(anthropic_response("정제수, 글리세린"))
    client = AnthropicVision(HAIKU, client=SimpleNamespace(messages=messages))

    text = client.read_text(jpeg(), "읽어라")

    assert text == "정제수, 글리세린"
    image, prompt = messages.kwargs["messages"][0]["content"]
    assert image["source"]["media_type"] == "image/jpeg"
    assert base64.b64decode(image["source"]["data"]) == jpeg()
    assert prompt == {"type": "text", "text": "읽어라"}
    assert (client.last_usage.input_tokens, client.last_usage.output_tokens) == (100, 20)


@pytest.mark.parametrize(
    ("stop_reason", "error"), [("refusal", LLMRefusalError), ("max_tokens", LLMTruncatedError)]
)
def test_anthropic_stop_reasons_raise_after_recording_usage(stop_reason, error) -> None:
    messages = Recorder(anthropic_response("", stop_reason))
    client = AnthropicVision(HAIKU, client=SimpleNamespace(messages=messages))

    with pytest.raises(error):
        client.read_text(jpeg(), "읽어라")
    assert client.last_usage is not None


def test_openai_asks_for_original_detail_and_does_not_store_the_request() -> None:
    responses = Recorder(openai_response("Aqua, Glycerin"))
    client = OpenAIVision(
        "gpt-6.2-sol", client=SimpleNamespace(responses=responses), confirm_large_model=True
    )

    assert client.read_text(jpeg(), "read") == "Aqua, Glycerin"
    image, prompt = responses.kwargs["input"][0]["content"]
    assert image["detail"] == "original"
    assert image["image_url"].startswith("data:image/jpeg;base64,")
    assert prompt == {"type": "input_text", "text": "read"}
    assert responses.kwargs["store"] is False
    assert client.last_usage.input_tokens == 200


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (openai_response("", status="incomplete"), LLMTruncatedError),
        (openai_response("", refusal="no"), LLMRefusalError),
    ],
)
def test_openai_incomplete_or_refused_answers_raise(response, error) -> None:
    client = OpenAIVision(
        "gpt-6.2-sol",
        client=SimpleNamespace(responses=Recorder(response)),
        confirm_large_model=True,
    )

    with pytest.raises(error):
        client.read_text(jpeg(), "read")
    assert client.last_usage is not None


@pytest.mark.parametrize(
    ("cls", "model"), [(AnthropicVision, "claude-sonnet-5-5"), (OpenAIVision, "gpt-6.2-sol")]
)
def test_large_models_need_confirmation(cls, model: str) -> None:
    with pytest.raises(LargeModelNotConfirmedError):
        cls(model, client=SimpleNamespace())


@pytest.mark.parametrize("cls", [AnthropicVision, OpenAIVision])
def test_real_clients_cannot_be_built_in_tests(cls) -> None:
    with pytest.raises(RealLLMBlockedError):
        cls(HAIKU)


def test_image_tokens_follow_each_vendors_patch_rule() -> None:
    assert anthropic_image_tokens(1000, 1000) == 36 * 36
    assert anthropic_image_tokens(6000, 4000) == 4784  # 상한
    assert openai_image_tokens(320, 320) == 120  # 10x10 패치 x 1.2
    assert openai_image_tokens(4096, 3072) == 14746  # 원본 크기로 보낸다: 128x96 패치 x 1.2
    assert openai_image_tokens(10240, 320) == openai_image_tokens(5120, 160)  # 거절 상한 아래로


def test_metered_vision_records_cost_and_stops_before_exceeding_the_budget() -> None:
    inner = FakeVision(["a", "b"], model=HAIKU, max_output_tokens=1000)
    meter = CostMeter("run")

    MeteredVision(inner, meter, BudgetGuard(1.0), node="ocr").read_text(jpeg(), "p")

    assert meter.total_usd > 0 and meter.records[0].node == "ocr"
    with pytest.raises(BudgetExceededError):
        MeteredVision(inner, meter, BudgetGuard(meter.total_usd)).read_text(jpeg(), "p")
    assert inner.remaining == 1
