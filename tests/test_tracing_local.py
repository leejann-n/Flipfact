"""로컬 평가용 LangSmith 연결: 키가 없으면 아무것도 안 보내고, 있어도 내용은 가린다 (ADR-054)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import SecretStr

from fakes_agent import GOOD, TEXT, make_deps, make_retriever, supported
from fakes_langsmith import CaptureSession
from flipfact.clients.llm import FakeLLM, LLMMessage
from flipfact.clients.tracing import TracedLLM, local_tracing
from flipfact.observability.tracing import force_tracing_off
from flipfact.service.analysis import AnalysisService
from flipfact.service.models import AnalysisRequest


@pytest.fixture(autouse=True)
def reset():  # type: ignore[no-untyped-def]
    import langsmith

    yield
    langsmith.configure(client=None, enabled=None)


def run_traced(tmp_path: Path, key: str | None, session: CaptureSession) -> bool:
    llm = TracedLLM(FakeLLM([GOOD]), "draft_report")
    judge = TracedLLM(FakeLLM([supported(0, 1)]), "verify")
    service = AnalysisService(make_deps(make_retriever(tmp_path), llm, judge))
    secret = SecretStr(key) if key else None
    with local_tracing(secret, None, session=session, auto_batch=False) as active:
        service.analyze(AnalysisRequest(text=TEXT))
    return active


def test_without_a_key_nothing_is_sent(tmp_path: Path) -> None:
    session = CaptureSession()

    assert run_traced(tmp_path, None, session) is False
    assert session.bodies == []


def test_node_and_llm_spans_are_sent_without_any_content(tmp_path: Path) -> None:
    session = CaptureSession()

    assert run_traced(tmp_path, "test-key", session) is True

    sent = session.sent
    assert "draft_report" in sent and "llm:draft_report" in sent and "llm:verify" in sent
    assert "draft_report_v3" in sent  # 프롬프트 버전 태그
    for secret in ("정제수", "페녹시에탄올", "메탄올", "사용한도", "별표"):
        assert secret not in sent
        assert secret.encode("unicode_escape").decode() not in sent


RUNTIME_KEYS = {"library_version", "library", "platform", "runtime", "runtime_version"}


def test_every_payload_has_empty_inputs_outputs_and_metadata(tmp_path: Path) -> None:
    """원문이 없는지만 보면, 설정 하나가 풀려도 오류용 가림 함수가 값을 덮어 통과한다(변이로 확인).

    그래서 나가는 본문의 칸 자체가 비어 있는지 본다.
    """
    session = CaptureSession()

    run_traced(tmp_path, "test-key", session)

    runs = [json.loads(body) for body in session.bodies]
    assert any("inputs" in r for r in runs) and any("outputs" in r for r in runs)
    for run in runs:
        assert run.get("inputs", {}) in ({}, None), run.get("name")
        assert run.get("outputs", {}) in ({}, None), run.get("name")
        assert run.get("extra", {}).get("metadata", {}) == {}, run.get("name")
        # 메타데이터를 가려도 SDK가 싣는 실행 환경 정보. 늘어나면 알아야 한다 (ADR-054)
        assert set(run.get("extra", {}).get("runtime", {})) <= RUNTIME_KEYS


def test_error_messages_are_redacted_too() -> None:
    session = CaptureSession()

    class Broken(FakeLLM):
        def complete(self, messages):  # type: ignore[no-untyped-def]
            raise ValueError("성분표에 있던 글: 비밀문구")

    with local_tracing(SecretStr("test-key"), None, session=session, auto_batch=False):
        with pytest.raises(ValueError):
            TracedLLM(Broken(), "draft_report").complete([LLMMessage(role="user", content="x")])

    assert "llm:draft_report" in session.sent and "비밀문구" not in session.sent
    assert "Traceback" not in session.sent


def test_local_tracing_works_even_after_the_service_switch(tmp_path: Path) -> None:
    force_tracing_off()
    session = CaptureSession()

    run_traced(tmp_path, "test-key", session)

    assert session.bodies


def test_the_traced_llm_keeps_usage_for_the_cost_meter() -> None:
    llm = TracedLLM(FakeLLM(["답"]), "draft_report")

    llm.complete([LLMMessage(role="user", content="질문")])

    assert llm.last_usage is not None and llm.model == "fake"
