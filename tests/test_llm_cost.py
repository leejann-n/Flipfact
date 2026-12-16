"""비용 계측과 상한 가드. 실제 API는 부르지 않는다(FakeLLM)."""

import json
from pathlib import Path

import pytest
from pydantic import BaseModel

from flipfact import config
from flipfact.clients.llm import FakeLLM, LLMMessage, LLMUsage, estimate_tokens
from flipfact.observability.cost import (
    BudgetExceededError,
    BudgetGuard,
    CostMeter,
    MeteredLLM,
    UnknownModelPriceError,
    cost_usd,
)


class Answer(BaseModel):
    text: str


MSG = [LLMMessage(role="user", content="안녕하세요 hello")]


def test_cost_uses_per_million_token_prices() -> None:
    assert cost_usd("claude-haiku-5-5", 100_000, 100_000) == pytest.approx(0.01 + 0.05)
    assert cost_usd("claude-sonnet-5-5", 500_000, 100_000) == pytest.approx(1.0 + 1.0)


def test_haiku_long_prompt_uses_higher_prices() -> None:
    short = cost_usd("claude-haiku-5-5", 100_000, 1000)
    long = cost_usd("claude-haiku-5-5", 100_001, 1000)

    assert long > short * 4  # 입력 단가가 5배, 출력 단가도 5배


def test_unknown_model_price_is_refused_not_guessed() -> None:
    with pytest.raises(UnknownModelPriceError):
        cost_usd("claude-unknown-9", 1, 1)


def test_estimate_tokens_is_conservative_for_korean() -> None:
    assert estimate_tokens("가나다") == 6
    assert estimate_tokens("abc") == 3


def test_meter_records_cumulative_cost_and_writes_jsonl(tmp_path: Path) -> None:
    log = tmp_path / "calls.jsonl"
    meter = CostMeter("run-1", log)

    meter.record(
        "draft_report", LLMUsage(model="claude-haiku-5-5", input_tokens=1000, output_tokens=500)
    )
    meter.record("verify", LLMUsage(model="claude-haiku-5-5", input_tokens=2000, output_tokens=100))

    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [r["node"] for r in rows] == ["draft_report", "verify"]
    assert rows[1]["cumulative_usd"] == pytest.approx(rows[0]["cost_usd"] + rows[1]["cost_usd"])
    assert meter.total_tokens == (3000, 600)
    assert "api_key" not in log.read_text(encoding="utf-8").lower()  # 키·프롬프트는 남기지 않는다


def test_guard_stops_before_the_call_when_worst_case_exceeds_budget() -> None:
    fake = FakeLLM([Answer(text="x")])
    fake.model = "claude-sonnet-5-5"
    fake.max_output_tokens = 4000  # 최악치 출력 비용 $0.04
    meter = CostMeter("r")
    llm = MeteredLLM(fake, meter, BudgetGuard(max_usd=0.01))

    with pytest.raises(BudgetExceededError):
        llm.complete_structured(MSG, Answer)

    assert fake.calls == []  # 호출하지 않았다
    assert meter.records == []


def test_guard_allows_call_within_budget_and_records_usage() -> None:
    fake = FakeLLM([Answer(text="ok")])
    meter = CostMeter("r")
    llm = MeteredLLM(fake, meter, BudgetGuard(max_usd=1.0)).for_node("draft_report")

    result = llm.complete_structured(MSG, Answer)

    assert result.text == "ok"
    assert [r.node for r in meter.records] == ["draft_report"]
    assert meter.records[0].model == "fake"


def test_guard_stops_when_cumulative_cost_reached_the_limit() -> None:
    fake = FakeLLM(["a", "b"])
    fake.model = "claude-haiku-5-5"
    meter = CostMeter("r")
    meter.record("x", LLMUsage(model="claude-haiku-5-5", input_tokens=10, output_tokens=2_000_000))
    llm = MeteredLLM(fake, meter, BudgetGuard(max_usd=1.0))  # 이미 $1.0

    with pytest.raises(BudgetExceededError):
        llm.complete(MSG)


def test_billed_call_that_raises_is_still_recorded() -> None:
    class Truncating(FakeLLM):
        def complete(self, messages):  # type: ignore[no-untyped-def]
            self.last_usage = LLMUsage(model="fake", input_tokens=10, output_tokens=20)
            raise RuntimeError("max_tokens에서 잘렸다")

    meter = CostMeter("r")
    llm = MeteredLLM(Truncating(), meter, BudgetGuard())

    with pytest.raises(RuntimeError):
        llm.complete(MSG)

    assert len(meter.records) == 1  # 과금된 호출은 오류여도 센다


def test_default_budget_is_one_dollar_and_every_configured_model_has_prices() -> None:
    assert config.LLM_DEFAULT_MAX_COST_USD == 1.0
    for model, price in config.LLM_PRICES_USD_PER_MTOK.items():
        assert price["input"] >= 0 and price["output"] >= 0, model
