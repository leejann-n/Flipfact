# ruff: noqa: E501  (한국어 설명 줄 길이)
"""LLM 클라이언트 추상화 (ADR-003).

코드는 특정 회사의 SDK가 아니라 `LLMClient` 인터페이스만 호출한다.
구현체는 `AnthropicLLM`(실제 API)과 `FakeLLM`(테스트, 결정적)이다. OpenAI 구현체는 아직 없다.
모든 호출은 `last_usage`로 토큰 수를 남겨 비용 계측(`observability/cost.py`)이 쓴다.
**테스트(pytest) 안에서는 실제 API 클라이언트를 만들 수 없다.**
실제 호출은 사용자가 승인한 명령에서만 한다.
"""

import os
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, SecretStr

from flipfact import config

T = TypeVar("T", bound=BaseModel)

Role = Literal["system", "user", "assistant"]
CallKind = Literal["complete", "complete_structured", "choose_tool"]


class LLMMessage(BaseModel):
    role: Role
    content: str


class LLMUsage(BaseModel):
    """호출 한 건의 토큰 사용량. 비용은 여기에 단가를 곱해 계산한다."""

    model: str
    input_tokens: int
    output_tokens: int  # 생각(thinking) 토큰도 출력으로 과금되므로 포함된 값이다


class ToolSpec(BaseModel):
    """모델에게 알려 주는 도구 하나. `parameters`는 JSON Schema다."""

    name: str
    description: str
    parameters: dict[str, Any]


class ToolCall(BaseModel):
    """모델이 고른 도구와 인자. 실행은 호출한 쪽의 코드가 한다."""

    name: str
    arguments: dict[str, Any]


def estimate_tokens(text: str) -> int:
    """호출 전에 쓰는 보수적인 토큰 추정. 한글 등 비 ASCII 글자는 2토큰, ASCII는 1토큰으로 센다.

    실제보다 크게 잡는 것이 목적이다(비용 상한 가드의 최악치 계산).
    실제 값은 호출 뒤 `last_usage`로 안다.
    """
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


class RealLLMBlockedError(RuntimeError):
    """테스트(pytest) 안에서 실제 LLM 클라이언트를 만들려 할 때 난다."""


class LargeModelNotConfirmedError(RuntimeError):
    """작은 모델(기본 모델)이 아닌 모델을 명시적 승인 없이 쓰려 할 때 난다."""


class LLMRefusalError(RuntimeError):
    """모델이 안전상 이유로 답하지 않았다 (`stop_reason == "refusal"`)."""


class LLMTruncatedError(RuntimeError):
    """`max_tokens`에서 잘려 구조화 출력이 완성되지 않았다."""


class LLMUnavailableError(RuntimeError):
    """API가 호출을 받아 주지 않았다(콘솔 월 한도·크레딧 부족·키 거절·429·서버 오류·연결 실패).

    메시지에는 오류 종류와 상태 코드만 싣는다. 응답 본문과 키는 화면·로그로 갈 수 있어 싣지 않는다.
    """


@contextmanager
def translate_api_errors() -> Iterator[None]:
    """SDK의 API 오류(`anthropic.APIError`)만 `LLMUnavailableError`로 바꾼다. 우리 코드의 버그는 그대로 낸다."""
    import anthropic

    try:
        yield
    except anthropic.APIError as error:
        status = getattr(error, "status_code", None)
        detail = f"상태 {status}" if status else type(error).__name__
        raise LLMUnavailableError(f"Anthropic API가 요청을 받지 않았다({detail})") from error


class LLMClient(ABC):
    """모든 LLM provider가 따르는 공통 인터페이스."""

    model: str = "unknown"
    max_output_tokens: int = 4096  # 호출 한 번의 출력 상한(비용 가드의 최악치 계산에 쓴다)
    last_usage: LLMUsage | None = None  # 가장 최근 호출의 사용량

    @abstractmethod
    def complete(self, messages: Sequence[LLMMessage]) -> str:
        """자유 형식 텍스트 응답을 돌려준다."""

    @abstractmethod
    def complete_structured(self, messages: Sequence[LLMMessage], schema: type[T]) -> T:
        """`schema`(Pydantic 모델)에 맞게 검증된 구조화 응답을 돌려준다."""

    def choose_tool(
        self, messages: Sequence[LLMMessage], tools: Sequence[ToolSpec]
    ) -> ToolCall | None:
        """한 번 호출해 모델이 처음 고른 도구를 돌려준다. 안 골랐으면 None."""
        raise NotImplementedError(f"{type(self).__name__}은 도구 호출을 지원하지 않는다.")


class FakeLLMExhaustedError(RuntimeError):
    """준비한 응답보다 더 많이 호출했을 때 발생한다."""


class LLMCall(BaseModel):
    """FakeLLM이 기록한 호출 한 건."""

    kind: CallKind
    messages: tuple[LLMMessage, ...]
    schema_type: type[BaseModel] | None = None
    tool_names: tuple[str, ...] = ()


class FakeLLM(LLMClient):
    """미리 정해 둔 응답을 순서대로 돌려주는 테스트용 LLM.

    - `complete`: 응답은 문자열이어야 한다.
    - `complete_structured`: 응답은 Pydantic 모델, dict, JSON 문자열 중 하나이고
      `schema`로 검증한다. 맞지 않으면 `ValidationError`가 난다.
    - `choose_tool`: 응답은 `ToolCall`이고, 문자열이면 도구를 안 고른 것이다.
    - 받은 호출은 `calls`에 기록되고, 응답이 모자라면 `FakeLLMExhaustedError`가 난다.
    """

    model = "fake"

    def __init__(self, responses: Iterable[str | BaseModel | dict[str, Any]] = ()) -> None:
        self._responses: deque[str | BaseModel | dict[str, Any]] = deque(responses)
        self.calls: list[LLMCall] = []

    @property
    def remaining(self) -> int:
        return len(self._responses)

    def complete(self, messages: Sequence[LLMMessage]) -> str:
        self.calls.append(LLMCall(kind="complete", messages=tuple(messages)))
        response = self._next_response()
        if not isinstance(response, str):
            raise TypeError(f"complete()의 응답은 str이어야 한다: {type(response).__name__}")
        self._record_usage(messages, response)
        return response

    def complete_structured(self, messages: Sequence[LLMMessage], schema: type[T]) -> T:
        self.calls.append(
            LLMCall(kind="complete_structured", messages=tuple(messages), schema_type=schema)
        )
        response = self._next_response()
        if isinstance(response, str):
            result = schema.model_validate_json(response)
        elif isinstance(response, schema):
            result = response
        elif isinstance(response, BaseModel):
            result = schema.model_validate(response.model_dump())
        else:
            result = schema.model_validate(response)
        self._record_usage(messages, result.model_dump_json())
        return result

    def choose_tool(
        self, messages: Sequence[LLMMessage], tools: Sequence[ToolSpec]
    ) -> ToolCall | None:
        self.calls.append(
            LLMCall(
                kind="choose_tool",
                messages=tuple(messages),
                tool_names=tuple(t.name for t in tools),
            )
        )
        response = self._next_response()
        if isinstance(response, ToolCall):
            self._record_usage(messages, response.model_dump_json())
            return response
        if not isinstance(response, str):
            raise TypeError(f"choose_tool()의 응답은 ToolCall이나 str이어야 한다: {response!r}")
        self._record_usage(messages, response)
        return None

    def _record_usage(self, messages: Sequence[LLMMessage], output: str) -> None:
        """가짜 토큰 수: 입력·출력 글자로 추정한다(결정적). 비용 가드 테스트에서 쓴다."""
        self.last_usage = LLMUsage(
            model=self.model,
            input_tokens=estimate_tokens("".join(m.content for m in messages)),
            output_tokens=estimate_tokens(output),
        )

    def _next_response(self) -> str | BaseModel | dict[str, Any]:
        if not self._responses:
            raise FakeLLMExhaustedError("FakeLLM에 준비된 응답이 더 없다.")
        return self._responses.popleft()


class AnthropicLLM(LLMClient):
    """Anthropic Messages API 구현체. 구조화 출력은 `messages.parse`(Pydantic)로 받는다.

    - 샘플링 인자(temperature 등)와 생각 설정은 보내지 않는다(Haiku 5.5·Sonnet 5.5는 기본값만 허용).
    - SDK가 429·5xx·연결 오류를 알아서 재시도한다(`max_retries`). 요청 하나의 제한은 `timeout`초다.
    - 기본 모델이 아닌 모델은 `confirm_large_model=True`가 있어야 만들어진다(경로와 상관없이).
    - 테스트에서는 `client`에 가짜 SDK 객체를 넣어 요청 모양만 검증한다. `client`가 없으면
      진짜 SDK 클라이언트를 만들며, pytest 안에서는 만들 수 없다(`RealLLMBlockedError`).
    """

    def __init__(
        self,
        model: str,
        *,
        api_key: SecretStr | None = None,
        max_output_tokens: int = 4096,
        timeout: float = 120.0,
        max_retries: int = 2,
        client: Any | None = None,
        confirm_large_model: bool = False,
    ) -> None:
        if model not in config.LLM_MODELS_WITHOUT_CONFIRMATION and not confirm_large_model:
            raise LargeModelNotConfirmedError(
                f"모델 '{model}'은 기본 모델({config.DEV_LLM_MODEL})이 아니다. 큰 모델은 사용자의 "
                "승인을 받은 뒤 confirm_large_model(CLI는 --confirm-large-model)로 명시한다."
            )
        self.model = model
        self.max_output_tokens = max_output_tokens
        if client is None:
            if os.environ.get("PYTEST_CURRENT_TEST"):
                raise RealLLMBlockedError("테스트에서는 실제 LLM 클라이언트를 만들 수 없다.")
            if api_key is None:
                raise ValueError("ANTHROPIC_API_KEY가 없다. .env에 넣는다.")
            import anthropic

            client = anthropic.Anthropic(
                api_key=api_key.get_secret_value(), timeout=timeout, max_retries=max_retries
            )
        self._client = client

    def complete(self, messages: Sequence[LLMMessage]) -> str:
        system, turns = _split_system(messages)
        with translate_api_errors():
            response = self._client.messages.create(
                model=self.model, max_tokens=self.max_output_tokens, messages=turns, **system
            )
        self._record(response)
        _check_stop(response)
        return "".join(b.text for b in response.content if b.type == "text")

    def complete_structured(self, messages: Sequence[LLMMessage], schema: type[T]) -> T:
        system, turns = _split_system(messages)
        with translate_api_errors():
            response = self._client.messages.parse(
                model=self.model,
                max_tokens=self.max_output_tokens,
                messages=turns,
                output_format=schema,
                **system,
            )
        self._record(response)
        _check_stop(response)
        parsed = response.parsed_output
        if parsed is None:
            raise LLMTruncatedError("구조화 출력이 비어 있다.")
        return schema.model_validate(parsed.model_dump())  # 우리 스키마의 제약을 한 번 더 검증

    def choose_tool(
        self, messages: Sequence[LLMMessage], tools: Sequence[ToolSpec]
    ) -> ToolCall | None:
        system, turns = _split_system(messages)
        with translate_api_errors():
            response = self._client.messages.create(
                model=self.model,
                max_tokens=self.max_output_tokens,
                messages=turns,
                tools=[
                    {
                        "name": t.name,
                        "description": t.description,
                        "strict": True,
                        "input_schema": t.parameters,
                    }
                    for t in tools
                ],
                **system,
            )
        self._record(response)
        _check_stop(response)
        if response.stop_reason != "tool_use":
            return None
        block = next(b for b in response.content if b.type == "tool_use")
        return ToolCall(name=block.name, arguments=dict(block.input))

    def _record(self, response: Any) -> None:
        usage = response.usage
        self.last_usage = LLMUsage(
            model=self.model, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens
        )


def _split_system(messages: Sequence[LLMMessage]) -> tuple[dict[str, str], list[dict[str, str]]]:
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    turns = [{"role": m.role, "content": m.content} for m in messages if m.role != "system"]
    return ({"system": system} if system else {}), turns


def _check_stop(response: Any) -> None:
    if response.stop_reason == "refusal":
        raise LLMRefusalError("모델이 답하지 않았다(refusal).")
    if response.stop_reason == "max_tokens":
        raise LLMTruncatedError("max_tokens에서 잘렸다. 출력 상한을 늘리거나 입력을 줄인다.")
    if response.stop_reason == "schema_enforcement_failed":
        raise LLMTruncatedError("출력이 스키마에 맞지 않았다(schema_enforcement_failed).")
