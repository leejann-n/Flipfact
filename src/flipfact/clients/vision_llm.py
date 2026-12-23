"""이미지를 읽는 LLM 클라이언트 (Phase 06).

- Anthropic은 OCR 후보와 정답 초안에, OpenAI는 **정답 초안에만** 쓴다(ADR-028).
- 응답은 글 그대로 받는다. 뒤에 결정적 파서가 있어 구조화 출력이 필요 없고, 잘려도 사용량이 남는다.
- 큰 모델 승인과 pytest 차단 규칙은 `clients/llm.py`와 같다.
"""

import base64
import io
import math
import os
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Iterable
from typing import Any

from PIL import Image
from pydantic import BaseModel, SecretStr

from flipfact import config
from flipfact.clients.llm import (
    LargeModelNotConfirmedError,
    LLMRefusalError,
    LLMTruncatedError,
    LLMUsage,
    RealLLMBlockedError,
    _check_stop,
    estimate_tokens,
    translate_api_errors,
)
from flipfact.observability.cost import BudgetGuard, CostMeter, cost_usd

_ANTHROPIC_PATCH = 28
_ANTHROPIC_MAX_TOKENS = 4784
_OPENAI_PATCH = 32
_OPENAI_MULTIPLIER = 1.2  # 문서 표의 gpt-5.6 값. 표에 없는 gpt-6.x에는 가정이다


def _fit(width: int, height: int, max_edge: int) -> tuple[int, int]:
    scale = min(1.0, max_edge / max(width, height))
    return round(width * scale), round(height * scale)


def anthropic_image_tokens(width: int, height: int) -> int:
    """비용 추정용. 상한을 넘으면 API가 줄여 받으므로 상한이 최대다."""
    w, h = _fit(width, height, config.OCR_VISION_MAX_EDGE_PX)
    tokens = math.ceil(w / _ANTHROPIC_PATCH) * math.ceil(h / _ANTHROPIC_PATCH)
    return min(tokens, _ANTHROPIC_MAX_TOKENS)


def openai_image_tokens(width: int, height: int) -> int:
    w, h = _fit(width, height, config.OCR_OPENAI_MAX_EDGE_PX)
    patches = math.ceil(w / _OPENAI_PATCH) * math.ceil(h / _OPENAI_PATCH)
    return math.ceil(patches * _OPENAI_MULTIPLIER)


class VisionClient(ABC):
    model: str = "unknown"
    max_output_tokens: int = config.OCR_MAX_OUTPUT_TOKENS
    max_edge: int = config.OCR_VISION_MAX_EDGE_PX  # 보내기 전에 긴 변을 이 크기로 줄인다
    last_usage: LLMUsage | None = None

    @abstractmethod
    def read_text(self, image_jpeg: bytes, prompt: str) -> str:
        """이미지와 지시를 보내고 답 글을 돌려준다."""

    def image_tokens(self, width: int, height: int) -> int:
        return anthropic_image_tokens(width, height)


class VisionCall(BaseModel):
    size: tuple[int, int]
    prompt: str


class FakeVision(VisionClient):
    """준비한 답을 순서대로 돌려주는 테스트용 클라이언트."""

    def __init__(
        self,
        responses: Iterable[str] = (),
        *,
        model: str = "fake",
        max_output_tokens: int = config.OCR_MAX_OUTPUT_TOKENS,
    ) -> None:
        self.model = model
        self.max_output_tokens = max_output_tokens
        self._responses = deque(responses)
        self.calls: list[VisionCall] = []

    @property
    def remaining(self) -> int:
        return len(self._responses)

    def read_text(self, image_jpeg: bytes, prompt: str) -> str:
        size = Image.open(io.BytesIO(image_jpeg)).size
        self.calls.append(VisionCall(size=size, prompt=prompt))
        text = self._responses.popleft()
        self.last_usage = LLMUsage(
            model=self.model,
            input_tokens=self.image_tokens(*size) + estimate_tokens(prompt),
            output_tokens=estimate_tokens(text),
        )
        return text


def _require_confirmation(model: str, confirmed: bool) -> None:
    if model not in config.LLM_MODELS_WITHOUT_CONFIRMATION and not confirmed:
        raise LargeModelNotConfirmedError(
            f"모델 '{model}'은 승인 없이 쓰지 않는다. 승인 뒤 confirm_large_model로 명시한다."
        )


def _require_real_allowed(api_key: SecretStr | None, variable: str) -> str:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        raise RealLLMBlockedError("테스트에서는 실제 LLM 클라이언트를 만들 수 없다.")
    if api_key is None:
        raise ValueError(f"{variable}가 없다. .env에 넣는다.")
    return api_key.get_secret_value()


class AnthropicVision(VisionClient):
    def __init__(
        self,
        model: str,
        *,
        api_key: SecretStr | None = None,
        max_output_tokens: int = config.OCR_MAX_OUTPUT_TOKENS,
        client: Any | None = None,
        confirm_large_model: bool = False,
    ) -> None:
        _require_confirmation(model, confirm_large_model)
        self.model = model
        self.max_output_tokens = max_output_tokens
        if client is None:
            key = _require_real_allowed(api_key, "ANTHROPIC_API_KEY")
            import anthropic

            client = anthropic.Anthropic(api_key=key, timeout=120.0)
        self._client = client

    def read_text(self, image_jpeg: bytes, prompt: str) -> str:
        source = {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.b64encode(image_jpeg).decode(),
        }
        content = [{"type": "image", "source": source}, {"type": "text", "text": prompt}]
        with translate_api_errors():
            response = self._client.messages.create(
                model=self.model,
                max_tokens=self.max_output_tokens,
                messages=[{"role": "user", "content": content}],
            )
        usage = response.usage
        self.last_usage = LLMUsage(
            model=self.model, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens
        )
        _check_stop(response)
        return "".join(b.text for b in response.content if b.type == "text")


class OpenAIVision(VisionClient):
    max_edge = config.OCR_OPENAI_MAX_EDGE_PX

    def __init__(
        self,
        model: str,
        *,
        api_key: SecretStr | None = None,
        max_output_tokens: int = config.OCR_MAX_OUTPUT_TOKENS,
        client: Any | None = None,
        confirm_large_model: bool = False,
    ) -> None:
        _require_confirmation(model, confirm_large_model)
        self.model = model
        self.max_output_tokens = max_output_tokens
        if client is None:
            key = _require_real_allowed(api_key, "OPENAI_API_KEY")
            import openai

            client = openai.OpenAI(api_key=key, timeout=120.0)
        self._client = client

    def image_tokens(self, width: int, height: int) -> int:
        return openai_image_tokens(width, height)

    def read_text(self, image_jpeg: bytes, prompt: str) -> str:
        url = f"data:image/jpeg;base64,{base64.b64encode(image_jpeg).decode()}"
        content = [
            {"type": "input_image", "image_url": url, "detail": "original"},
            {"type": "input_text", "text": prompt},
        ]
        response = self._client.responses.create(
            model=self.model,
            input=[{"role": "user", "content": content}],
            max_output_tokens=self.max_output_tokens,
            reasoning={"effort": config.OCR_OPENAI_REASONING_EFFORT},
            store=False,  # 응답을 서버에 남기지 않는다
        )
        usage = response.usage
        self.last_usage = LLMUsage(
            model=self.model, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens
        )
        if response.status == "incomplete":
            raise LLMTruncatedError("출력이 끝까지 오지 않았다(incomplete).")
        parts = [p for item in response.output if item.type == "message" for p in item.content]
        if any(p.type == "refusal" for p in parts):
            raise LLMRefusalError("모델이 답하지 않았다(refusal).")
        return response.output_text


class MeteredVision(VisionClient):
    """호출 전 예산 확인, 호출 뒤 사용량 기록."""

    def __init__(
        self, inner: VisionClient, meter: CostMeter, guard: BudgetGuard, *, node: str = ""
    ) -> None:
        self._inner = inner
        self._meter = meter
        self._guard = guard
        self._node = node
        self.model = inner.model
        self.max_output_tokens = inner.max_output_tokens
        self.max_edge = inner.max_edge

    def image_tokens(self, width: int, height: int) -> int:
        return self._inner.image_tokens(width, height)

    def read_text(self, image_jpeg: bytes, prompt: str) -> str:
        size = Image.open(io.BytesIO(image_jpeg)).size
        tokens = self.image_tokens(*size) + estimate_tokens(prompt)
        self._guard.check(self._meter, cost_usd(self.model, tokens, self.max_output_tokens))
        self._inner.last_usage = None
        try:
            return self._inner.read_text(image_jpeg, prompt)
        finally:
            self.last_usage = self._inner.last_usage
            if self.last_usage is not None:
                self._meter.record(self._node, self.last_usage)
