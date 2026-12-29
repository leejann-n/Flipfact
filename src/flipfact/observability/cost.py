# ruff: noqa: E501  (한국어 설명 줄 길이)
"""LLM 호출의 토큰·비용 기록과 한 번 실행의 비용 상한 가드 (ADR-020).

- `CostMeter`: 호출마다 모델·토큰·예상 비용·누적 비용을 JSONL로 남긴다(키·프롬프트는 남기지 않는다).
- `BudgetGuard`: 호출 **전에** "누적 + 이번 호출의 최악치"가 상한을 넘으면 호출하지 않고 멈춘다.
  최악치 = 입력 토큰 추정(보수적) × 입력 단가 + `max_output_tokens` × 출력 단가.
  호출 뒤에도 누적이 상한을 넘었으면 다음 호출 전에 멈춘다.
- 비용은 **추정**이다(단가표는 `config.LLM_PRICES_USD_PER_MTOK`). 콘솔의 월 한도가 최종 안전장치다.
"""

import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from flipfact import config
from flipfact.clients.llm import (
    LLMClient,
    LLMMessage,
    LLMUsage,
    ToolCall,
    ToolSpec,
    estimate_tokens,
)

T = TypeVar("T", bound=BaseModel)
_PER_MTOK = 1_000_000


class UnknownModelPriceError(RuntimeError):
    """단가를 모르는 모델이다. 비용을 추측하지 않고 호출을 거부한다."""


class BudgetExceededError(RuntimeError):
    """한 번 실행의 비용 상한을 넘을 것이므로(또는 넘었으므로) 멈춘다."""


def _price(model: str) -> dict[str, float]:
    try:
        return config.LLM_PRICES_USD_PER_MTOK[model]
    except KeyError:
        raise UnknownModelPriceError(
            f"모델 '{model}'의 단가를 모른다. config.LLM_PRICES_USD_PER_MTOK에 공식 가격을 넣는다."
        ) from None


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """토큰 수에 단가를 곱한 예상 비용(USD). 프롬프트가 길면 긴 입력 단가(Haiku 5.5)를 쓴다."""
    price = _price(model)
    long_input = input_tokens > price.get("long_threshold", float("inf"))
    in_price = price["long_input"] if long_input else price["input"]
    out_price = price["long_output"] if long_input else price["output"]
    return (input_tokens * in_price + output_tokens * out_price) / _PER_MTOK


class CallRecord(BaseModel):
    time: str
    run_id: str
    node: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cumulative_usd: float


class CostMeter:
    """한 번 실행(run)의 호출 기록. `log_path`가 있으면 JSONL로 덧붙인다."""

    def __init__(self, run_id: str, log_path: Path | None = None) -> None:
        self.run_id = run_id
        self.records: list[CallRecord] = []
        self._log_path = log_path

    @property
    def total_usd(self) -> float:
        return self.records[-1].cumulative_usd if self.records else 0.0

    @property
    def cost_by_node(self) -> dict[str, float]:
        costs: dict[str, float] = {}
        for record in self.records:
            costs[record.node] = costs.get(record.node, 0.0) + record.cost_usd
        return costs

    @property
    def total_tokens(self) -> tuple[int, int]:
        return (
            sum(r.input_tokens for r in self.records),
            sum(r.output_tokens for r in self.records),
        )

    def record(self, node: str, usage: LLMUsage) -> CallRecord:
        cost = cost_usd(usage.model, usage.input_tokens, usage.output_tokens)
        record = CallRecord(
            time=datetime.now().isoformat(timespec="seconds"),
            run_id=self.run_id,
            node=node,
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=cost,
            cumulative_usd=self.total_usd + cost,
        )
        self.records.append(record)
        if self._log_path is not None:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_path.open("a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(record.model_dump(), ensure_ascii=False) + "\n")
        return record


class BudgetGuard:
    def __init__(self, max_usd: float = config.LLM_DEFAULT_MAX_COST_USD) -> None:
        self.max_usd = max_usd
        self.blocked_calls = 0  # 상한 때문에 호출하지 않고 멈춘 횟수 (요청별 비용 기록용)

    def worst_case_usd(self, llm: LLMClient, messages: Sequence[LLMMessage]) -> float:
        tokens = estimate_tokens("".join(m.content for m in messages))
        return cost_usd(llm.model, tokens, llm.max_output_tokens)

    def check_before(
        self, meter: CostMeter, llm: LLMClient, messages: Sequence[LLMMessage]
    ) -> None:
        self.check(meter, self.worst_case_usd(llm, messages))  # 단가를 모르면 여기서 거부된다

    def check(self, meter: CostMeter, worst: float) -> None:
        """이번 호출의 최악치를 이미 계산한 경우(이미지 입력 등)."""
        if meter.total_usd >= self.max_usd or meter.total_usd + worst > self.max_usd:
            self.blocked_calls += 1
            raise BudgetExceededError(
                f"비용 상한 ${self.max_usd:.2f} 초과 가능: 누적 ${meter.total_usd:.4f} + "
                f"이번 호출 최악치 ${worst:.4f}. 호출하지 않고 멈춘다."
            )


class MeteredLLM(LLMClient):
    """다른 `LLMClient`를 감싸 호출 전 예산 확인, 호출 뒤 사용량 기록을 한다."""

    def __init__(
        self, inner: LLMClient, meter: CostMeter, guard: BudgetGuard, node: str = ""
    ) -> None:
        self._inner = inner
        self._meter = meter
        self._guard = guard
        self._node = node
        self.model = inner.model
        self.max_output_tokens = inner.max_output_tokens

    def for_node(self, node: str) -> "MeteredLLM":
        """같은 계측기·가드를 쓰되 기록에 붙는 노드 이름만 다른 복사본."""
        return MeteredLLM(self._inner, self._meter, self._guard, node)

    def complete(self, messages: Sequence[LLMMessage]) -> str:
        self._guard.check_before(self._meter, self._inner, messages)
        self._inner.last_usage = None
        try:
            return self._inner.complete(messages)
        finally:
            self._after()

    def complete_structured(self, messages: Sequence[LLMMessage], schema: type[T]) -> T:
        self._guard.check_before(self._meter, self._inner, messages)
        self._inner.last_usage = None
        try:
            return self._inner.complete_structured(messages, schema)
        finally:
            self._after()

    def choose_tool(
        self, messages: Sequence[LLMMessage], tools: Sequence[ToolSpec]
    ) -> ToolCall | None:
        # 도구 설명과 스키마도 입력 토큰으로 과금되므로 최악치에 넣는다
        spec = LLMMessage(role="system", content="".join(t.model_dump_json() for t in tools))
        self._guard.check_before(self._meter, self._inner, [*messages, spec])
        self._inner.last_usage = None
        try:
            return self._inner.choose_tool(messages, tools)
        finally:
            self._after()

    def _after(self) -> None:
        """호출이 오류(거부·잘림)로 끝났어도 과금된 사용량은 기록한다."""
        usage = self._inner.last_usage
        self.last_usage = usage
        if usage is not None:
            self._meter.record(self._node, usage)
