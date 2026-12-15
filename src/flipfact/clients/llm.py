"""LLM 클라이언트 추상화.

코드는 특정 회사의 SDK가 아니라 `LLMClient` 인터페이스만 호출한다.
실제 provider 구현체(Anthropic, OpenAI)는 에이전트가 필요해지는 Phase 04에서 추가한다.
테스트에서는 `FakeLLM`을 주입해서 실제 API 호출 없이 결정적으로 검증한다.
"""

from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Iterable, Sequence
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

Role = Literal["system", "user", "assistant"]
CallKind = Literal["complete", "complete_structured"]


class LLMMessage(BaseModel):
    role: Role
    content: str


class LLMClient(ABC):
    """모든 LLM provider가 따르는 공통 인터페이스."""

    @abstractmethod
    def complete(self, messages: Sequence[LLMMessage]) -> str:
        """자유 형식 텍스트 응답을 돌려준다."""

    @abstractmethod
    def complete_structured(self, messages: Sequence[LLMMessage], schema: type[T]) -> T:
        """`schema`(Pydantic 모델)에 맞게 검증된 구조화 응답을 돌려준다."""


class FakeLLMExhaustedError(RuntimeError):
    """준비한 응답보다 더 많이 호출했을 때 발생한다."""


class LLMCall(BaseModel):
    """FakeLLM이 기록한 호출 한 건."""

    kind: CallKind
    messages: tuple[LLMMessage, ...]
    schema_type: type[BaseModel] | None = None


class FakeLLM(LLMClient):
    """미리 정해 둔 응답을 순서대로 돌려주는 테스트용 LLM.

    - `complete`: 응답은 문자열이어야 한다.
    - `complete_structured`: 응답은 Pydantic 모델, dict, JSON 문자열 중 하나이고
      `schema`로 검증한다. 맞지 않으면 `ValidationError`가 난다.
    - 받은 호출은 `calls`에 기록되고, 응답이 모자라면 `FakeLLMExhaustedError`가 난다.
    """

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
        return response

    def complete_structured(self, messages: Sequence[LLMMessage], schema: type[T]) -> T:
        self.calls.append(
            LLMCall(kind="complete_structured", messages=tuple(messages), schema_type=schema)
        )
        response = self._next_response()
        if isinstance(response, str):
            return schema.model_validate_json(response)
        if isinstance(response, schema):
            return response
        if isinstance(response, BaseModel):
            return schema.model_validate(response.model_dump())
        return schema.model_validate(response)

    def _next_response(self) -> str | BaseModel | dict[str, Any]:
        if not self._responses:
            raise FakeLLMExhaustedError("FakeLLM에 준비된 응답이 더 없다.")
        return self._responses.popleft()
