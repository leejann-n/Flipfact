"""LLM 추상화와 FakeLLM 테스트.

FakeLLM으로 "LLM을 호출하는 코드"를 실제 API 없이 결정적으로 테스트할 수 있어야 한다.
"""

import pytest
from pydantic import BaseModel, ValidationError

from flipfact.clients.llm import (
    FakeLLM,
    FakeLLMExhaustedError,
    LLMClient,
    LLMMessage,
)


class Verdict(BaseModel):
    ingredient: str
    safe: bool


# ---- FakeLLM을 주입받는 "테스트 대상 코드"의 예 ------------------------------------------


def summarize(llm: LLMClient, text: str) -> str:
    return llm.complete([LLMMessage(role="user", content=f"요약: {text}")])


def judge(llm: LLMClient, ingredient: str) -> Verdict:
    return llm.complete_structured(
        [
            LLMMessage(role="system", content="성분을 판정한다."),
            LLMMessage(role="user", content=ingredient),
        ],
        Verdict,
    )


# ---- 테스트 ---------------------------------------------------------------------------


def test_fake_llm_satisfies_interface() -> None:
    assert isinstance(FakeLLM(), LLMClient)


def test_complete_returns_scripted_responses_in_order() -> None:
    llm = FakeLLM(["첫째", "둘째"])

    assert summarize(llm, "a") == "첫째"
    assert summarize(llm, "b") == "둘째"


def test_calls_are_recorded() -> None:
    llm = FakeLLM(["ok"])

    summarize(llm, "본문")

    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call.kind == "complete"
    assert call.messages[0].content == "요약: 본문"
    assert call.schema_type is None


def test_structured_accepts_model_instance() -> None:
    llm = FakeLLM([Verdict(ingredient="글리세린", safe=True)])

    result = judge(llm, "글리세린")

    assert result == Verdict(ingredient="글리세린", safe=True)
    assert llm.calls[0].kind == "complete_structured"
    assert llm.calls[0].schema_type is Verdict


def test_structured_accepts_dict_and_json_string() -> None:
    llm = FakeLLM(
        [
            {"ingredient": "정제수", "safe": True},
            '{"ingredient": "향료", "safe": false}',
        ]
    )

    assert judge(llm, "정제수").safe is True
    assert judge(llm, "향료").safe is False


def test_structured_validates_against_schema() -> None:
    llm = FakeLLM(['{"ingredient": "향료"}'])  # safe 필드 누락

    with pytest.raises(ValidationError):
        judge(llm, "향료")


def test_structured_rejects_model_of_other_type() -> None:
    class Other(BaseModel):
        x: int

    llm = FakeLLM([Other(x=1)])

    with pytest.raises(ValidationError):
        judge(llm, "글리세린")


def test_exhausted_responses_raise_clear_error() -> None:
    llm = FakeLLM(["only one"])
    summarize(llm, "a")

    with pytest.raises(FakeLLMExhaustedError):
        summarize(llm, "b")


def test_complete_rejects_non_string_response() -> None:
    llm = FakeLLM([Verdict(ingredient="x", safe=True)])

    with pytest.raises(TypeError):
        summarize(llm, "a")


def test_remaining_counts_unused_responses() -> None:
    llm = FakeLLM(["a", "b", "c"])
    summarize(llm, "x")

    assert llm.remaining == 2
