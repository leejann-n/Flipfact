"""로컬 평가용 LangSmith 트레이싱 (Phase 11, ADR-054). 외부 호출이므로 `clients/`에 둔다.

- 서비스 경로는 트레이싱을 끈다(`observability/tracing.py`). 켜는 길은 `local_tracing` 하나이고,
  부르는 곳은 로컬 측정 스크립트뿐이다. 입력은 dev 평가셋만 쓴다.
- 입력·출력·메타데이터는 가리고, **오류 문구도 가린다**. SDK의 `HIDE_INPUTS`·`HIDE_OUTPUTS`는 오류
  문자열(예외 내용과 트레이스백)을 가리지 않아 전용 가림 함수를 함께 준다.
- 나가는 것: 노드·span 이름, 시작·끝 시각, 태그(프롬프트 버전, 모델명), 성공·실패.
- 키는 `.env`의 값을 여기로 직접 넘긴다. 환경 변수를 켜지 않아도 되고, 켜지도 않는다.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, TypeVar

import langsmith
from pydantic import BaseModel, SecretStr

from flipfact import config
from flipfact.clients.llm import LLMClient, LLMMessage

T = TypeVar("T", bound=BaseModel)
REDACTED = "redacted"


def _redact(data: dict) -> dict:
    return {key: REDACTED for key in data}


@contextmanager
def local_tracing(
    api_key: SecretStr | None,
    endpoint: str | None,
    *,
    session: Any | None = None,
    auto_batch: bool = True,
) -> Iterator[bool]:
    """키가 있으면 이 블록 안의 실행을 LangSmith로 보낸다. 켰는지를 돌려준다."""
    if api_key is None:
        yield False
        return
    client = langsmith.Client(
        api_url=endpoint,
        api_key=api_key.get_secret_value(),
        hide_inputs=True,
        hide_outputs=True,
        hide_metadata=True,
        anonymizer=_redact,  # 위 셋이 True면 오류 문구에만 쓰인다
        omit_traced_runtime_info=True,
        session=session,
        auto_batch_tracing=auto_batch,
    )
    with langsmith.tracing_context(
        enabled=True,
        client=client,
        project_name=config.LANGSMITH_PROJECT,
        tags=list(config.LANGSMITH_TAGS),
    ):
        try:
            yield True
        finally:
            client.flush()


class TracedLLM(LLMClient):
    """LLM 호출 하나를 span 하나로 남긴다. LangGraph 밖의 SDK 직접 호출이라 따로 감싼다.

    트레이싱이 꺼져 있으면 span은 아무 일도 하지 않는다. 메시지와 응답은 span에 싣지 않는다.
    """

    def __init__(self, inner: LLMClient, node: str) -> None:
        self._inner = inner
        self._node = node
        self.model = inner.model
        self.max_output_tokens = inner.max_output_tokens

    def complete(self, messages: Sequence[LLMMessage]) -> str:
        with self._span():
            try:
                return self._inner.complete(messages)
            finally:
                self.last_usage = self._inner.last_usage

    def complete_structured(self, messages: Sequence[LLMMessage], schema: type[T]) -> T:
        with self._span():
            try:
                return self._inner.complete_structured(messages, schema)
            finally:
                self.last_usage = self._inner.last_usage

    @property
    def last_usage(self):  # type: ignore[no-untyped-def]
        return self._inner.last_usage

    @last_usage.setter
    def last_usage(self, value) -> None:  # type: ignore[no-untyped-def]
        self._inner.last_usage = value

    def _span(self):  # type: ignore[no-untyped-def]
        return langsmith.trace(
            name=f"llm:{self._node}", run_type="llm", inputs={}, tags=[self.model]
        )
