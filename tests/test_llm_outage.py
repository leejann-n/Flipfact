"""Anthropic API가 오류를 낼 때(콘솔 월 한도·크레딧 부족·429·네트워크) 앱이 어떻게 보이는지.

원칙: 오류 화면 대신 "AI 설명 없이 판정과 근거만" 안내로 내려간다. 규정 판정은 LLM 없이도 나온다.
실제 API는 부르지 않는다. 가짜 SDK 객체가 `anthropic`의 진짜 오류 클래스를 던진다.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest
from streamlit.testing.v1 import AppTest

from fakes_agent import TEXT, jpeg_bytes, make_deps, make_retriever
from flipfact.api.main import Runtime
from flipfact.clients.llm import AnthropicLLM, LLMMessage, LLMUnavailableError
from flipfact.clients.vision_llm import AnthropicVision
from flipfact.observability.ledger import RequestLedger
from flipfact.ocr.base import OcrEngine, OcrOutput
from flipfact.service.analysis import AnalysisService
from flipfact.service.factory import make_service_factory
from flipfact.service.guarded import GuardedAnalysis
from flipfact.service.limits import KST, UsageLimiter, UsageLimits
from flipfact.service.models import AnalysisRequest

SECRET_KEY = "sk-ant-api03-SECRETSECRETSECRET"
SECRET_BODY = "your credit balance is too low (본문 속 문구)"
MSGS = [LLMMessage(role="user", content="질문")]
REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def status_error(cls: type[anthropic.APIStatusError], status: int) -> anthropic.APIStatusError:
    response = httpx2.Response(
        status, request=REQUEST, json={"error": {"type": "x", "message": SECRET_BODY}}
    )
    return cls(SECRET_BODY, response=response, body={"error": {"message": SECRET_BODY}})


FAILURES = {
    "크레딧 부족(400)": lambda: status_error(anthropic.BadRequestError, 400),
    "키 거절(401)": lambda: status_error(anthropic.AuthenticationError, 401),
    "권한·월 한도(403)": lambda: status_error(anthropic.PermissionDeniedError, 403),
    "너무 많은 요청(429)": lambda: status_error(anthropic.RateLimitError, 429),
    "서버 오류(500)": lambda: status_error(anthropic.InternalServerError, 500),
    "연결 실패": lambda: anthropic.APIConnectionError(request=REQUEST),
    "시간 초과": lambda: anthropic.APITimeoutError(request=REQUEST),
}


class RaisingSDK:
    """`messages.create/parse`가 항상 주어진 오류를 던지는 가짜 SDK."""

    def __init__(self, make_error) -> None:  # type: ignore[no-untyped-def]
        self.calls = 0
        self._make_error = make_error
        self.messages = SimpleNamespace(create=self._raise, parse=self._raise)

    def _raise(self, **_: Any) -> Any:
        self.calls += 1
        raise self._make_error()


class RaisingOcr(OcrEngine):
    """사진 읽기 단계에서 AI 서비스가 막힌 상황을 흉내 낸다(클라이언트 변환은 위 테스트가 본다)."""

    name = "raising-ocr"

    def read(self, image) -> OcrOutput:  # type: ignore[no-untyped-def]
        raise LLMUnavailableError("Anthropic API가 요청을 받지 않았다(상태 403)")


def failing_llm(make_error) -> AnthropicLLM:  # type: ignore[no-untyped-def]
    return AnthropicLLM("claude-haiku-5-5", client=RaisingSDK(make_error))


# --- 1. 클라이언트: SDK 오류를 하나의 우리 예외로 바꾼다 ----------------------------------------


@pytest.mark.parametrize("name", FAILURES)
def test_complete_turns_api_errors_into_llm_unavailable(name: str) -> None:
    with pytest.raises(LLMUnavailableError):
        failing_llm(FAILURES[name]).complete(MSGS)


@pytest.mark.parametrize("name", FAILURES)
def test_complete_structured_turns_api_errors_into_llm_unavailable(name: str) -> None:
    from pydantic import BaseModel

    class Answer(BaseModel):
        text: str

    with pytest.raises(LLMUnavailableError):
        failing_llm(FAILURES[name]).complete_structured(MSGS, Answer)


def test_the_message_has_no_response_body_and_no_key() -> None:
    """예외 문구는 화면과 로그로 갈 수 있다. 응답 본문과 키는 싣지 않고 종류·상태만 싣는다."""
    llm = failing_llm(FAILURES["크레딧 부족(400)"])

    with pytest.raises(LLMUnavailableError) as caught:
        llm.complete(MSGS)

    text = str(caught.value)
    assert SECRET_BODY not in text and SECRET_KEY not in text and "sk-ant" not in text
    assert "400" in text  # 상태 코드는 운영자가 원인을 가르는 데 쓴다


def test_non_api_errors_are_not_swallowed() -> None:
    """우리 코드의 버그(예: 키워드 오타)까지 "AI 서비스 장애"로 숨기지 않는다."""

    class Broken:
        messages = SimpleNamespace(
            create=lambda **_: (_ for _ in ()).throw(TypeError("버그")),
            parse=lambda **_: (_ for _ in ()).throw(TypeError("버그")),
        )

    with pytest.raises(TypeError):
        AnthropicLLM("claude-haiku-5-5", client=Broken()).complete(MSGS)


def test_vision_client_turns_api_errors_into_llm_unavailable() -> None:
    vision = AnthropicVision("claude-haiku-5-5", client=RaisingSDK(FAILURES["권한·월 한도(403)"]))

    with pytest.raises(LLMUnavailableError):
        vision.read_text(jpeg_bytes(), "읽어 줘")


# --- 2. 서비스: 규정 판정은 그대로, 설명만 빠지고, 이유 코드가 붙는다 ---------------------------


def guarded(tmp_path: Path, llm, *, ocr=None):  # type: ignore[no-untyped-def]
    retriever = make_retriever(tmp_path)
    ledger_path = tmp_path / "ledger.jsonl"
    lines: list[str] = []
    limiter = UsageLimiter(now=lambda: datetime(2026, 12, 23, 12, tzinfo=KST))

    def factory(meter, guard):  # type: ignore[no-untyped-def]
        return AnalysisService(make_deps(retriever, llm, llm, ocr=ocr))

    app = GuardedAnalysis(limiter, factory, ledger=RequestLedger(ledger_path, echo=lines.append))
    return app, ledger_path, lines


def test_text_analysis_falls_back_to_the_deterministic_report(tmp_path: Path) -> None:
    llm = failing_llm(FAILURES["크레딧 부족(400)"])
    app, _, _ = guarded(tmp_path, llm)

    result = app.run(AnalysisRequest(text=TEXT), "session-aaaa")

    assert result.degraded_reason == "llm_unavailable"
    report = result.report
    assert report.analysis.tokens  # 규정 판정과 성분 읽기는 LLM 없이 그대로 나온다
    assert report.evidence
    assert not [c for c in report.claims if c.origin == "llm"]  # AI 설명 문장은 없다
    assert "AI 설명 없이" in report.uncertainty_notes[0]  # 쉬운 말 안내가 맨 앞에 있다


def test_an_outage_that_hits_only_the_verification_step_also_shows_the_notice(
    tmp_path: Path,
) -> None:
    """초안은 성공해도 검증 호출에서 막히면 "AI 설명 없이" 안내가 나온다(문장이 틀린 게 아니다)."""
    from fakes_agent import GOOD
    from flipfact.clients.llm import FakeLLM

    draft = FakeLLM([GOOD] * 4)
    draft.model = "claude-haiku-5-5"
    retriever = make_retriever(tmp_path)
    judge = failing_llm(FAILURES["권한·월 한도(403)"])
    limiter = UsageLimiter(now=lambda: datetime(2026, 12, 23, 12, tzinfo=KST))
    app = GuardedAnalysis(limiter, lambda m, g: AnalysisService(make_deps(retriever, draft, judge)))

    result = app.run(AnalysisRequest(text=TEXT), "session-aaaa")

    assert result.degraded_reason == "llm_unavailable"
    assert not [c for c in result.report.claims if c.origin == "llm"]  # 검증 못 한 문장은 안 보인다
    assert "AI 설명 없이" in result.report.uncertainty_notes[0]


def test_the_draft_is_not_retried_after_the_service_says_no(tmp_path: Path) -> None:
    """초안이 막히면 검증 재시도 고리를 돌지 않는다(SDK가 안에서 이미 재시도한다)."""
    sdk = RaisingSDK(FAILURES["너무 많은 요청(429)"])
    app, _, _ = guarded(tmp_path, AnthropicLLM("claude-haiku-5-5", client=sdk))

    app.run(AnalysisRequest(text=TEXT), "session-aaaa")

    assert sdk.calls == 1


def test_the_ledger_records_the_reason_and_leaks_nothing(tmp_path: Path) -> None:
    app, ledger_path, lines = guarded(tmp_path, failing_llm(FAILURES["크레딧 부족(400)"]))

    app.run(AnalysisRequest(text=TEXT), "SESSION-secret-1234")

    (row,) = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    assert row["degraded_reason"] == "llm_unavailable"
    assert (row["granted_mode"], row["outcome"], row["cost_usd"]) == ("full", "ok", 0.0)
    blob = ledger_path.read_text(encoding="utf-8") + "".join(lines)
    for secret in (SECRET_BODY, SECRET_KEY, "SESSION-secret-1234", "비밀"):
        assert secret not in blob


def test_a_limit_reason_is_not_overwritten_by_the_outage(tmp_path: Path) -> None:
    """이미 한도로 AI 없이 내려간 요청은 한도 이유를 유지한다(LLM을 안 불렀으니 장애가 아니다)."""
    sdk = RaisingSDK(FAILURES["크레딧 부족(400)"])
    retriever = make_retriever(tmp_path)
    limiter = UsageLimiter(
        UsageLimits(session_total=0), now=lambda: datetime(2026, 12, 23, 12, tzinfo=KST)
    )
    llm = AnthropicLLM("claude-haiku-5-5", client=sdk)
    app = GuardedAnalysis(limiter, lambda m, g: AnalysisService(make_deps(retriever, llm, llm)))

    result = app.run(AnalysisRequest(text=TEXT), "session-aaaa")

    assert result.degraded_reason == "session_limit"
    assert sdk.calls == 0


def test_photo_analysis_reports_that_the_photo_could_not_be_read(tmp_path: Path) -> None:
    """사진은 읽는 단계부터 AI가 필요하다. 오류 화면이 아니라 "읽지 못했다"는 안내가 나온다."""
    app, _, _ = guarded(tmp_path, failing_llm(FAILURES["크레딧 부족(400)"]), ocr=RaisingOcr())

    result = app.run(AnalysisRequest(image_bytes=jpeg_bytes()), "session-aaaa")

    assert not result.report.analysis.tokens
    assert any("사진을 읽는 중 실패" in n for n in result.report.uncertainty_notes)


# --- 3. 화면: 빨간 오류 상자 없이 안내가 보인다 --------------------------------------------------


def make_failing_runtime(tmp_path: Path) -> Runtime:
    base = make_deps(make_retriever(tmp_path), None)
    llm = failing_llm(FAILURES["크레딧 부족(400)"])
    llm.model = "claude-haiku-5-5"
    factory = make_service_factory(base, llm_builder=lambda: llm, judge_builder=lambda: llm)
    limiter = UsageLimiter(now=lambda: datetime(2026, 12, 23, 12, tzinfo=KST))
    return Runtime(
        analysis=GuardedAnalysis(limiter, factory),
        limiter=limiter,
        ingredients=None,  # type: ignore[arg-type]
        data_info=None,
        llm_enabled=True,
        photo_enabled=False,
    )


def script(runtime):  # type: ignore[no-untyped-def]  # AppTest가 소스만 떼어 실행한다
    from flipfact.ui.page import run

    run(runtime)


def test_the_screen_shows_the_fallback_notice_not_an_error(tmp_path: Path) -> None:
    runtime = make_failing_runtime(tmp_path)
    at = AppTest.from_function(script, kwargs={"runtime": runtime}, default_timeout=30).run()
    at.text_area(key="live_text").set_value(TEXT)
    at = at.button(key="live_run").click().run()

    assert not at.exception
    assert not at.error  # "분석 중 문제가 생겼습니다" 같은 빨간 상자가 없다
    assert any("AI 설명 없이 판정과 근거만" in i.value for i in at.info)


# --- 4. API: 200과 이유 코드로 알린다(서버 오류 500이 아니다) ------------------------------------


def test_the_api_answers_200_with_the_reason_code(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from flipfact.api.main import create_app

    runtime = make_failing_runtime(tmp_path)
    client = TestClient(create_app(runtime))

    response = client.post(
        "/analyze", json={"text": TEXT}, headers={"X-Session-Id": "session-aaaa"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["degraded_reason"] == "llm_unavailable"
    assert body["report"]["analysis"]["tokens"]
    assert SECRET_BODY not in response.text and "sk-ant" not in response.text
