"""POST /ask, POST /compare, GET /recalls와 HTTP 클라이언트. 가짜 LLM만 쓴다."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fakes_agent import TEXT, make_deps, make_retriever
from flipfact.api.remote import build_remote_runtime
from flipfact.clients.flipfact_api import FlipFactApiClient
from flipfact.service.analysis import AnalysisService
from flipfact.service.ask import ASK_MEDICAL_NOTICE, AskService
from flipfact.service.compare import CompareService
from flipfact.service.models import InvalidRequestError, Profile
from flipfact.service.recall import RecallLookup
from test_api import make_client, make_db
from test_service_ask import Llm, record


def with_features(tmp_path: Path, responses=None) -> TestClient:  # type: ignore[no-untyped-def]
    client, limiter = make_client(tmp_path, make_db(tmp_path / "t.sqlite"))
    service = AnalysisService(make_deps(make_retriever(tmp_path), None))
    recalls = RecallLookup([record("가상 크림")], "20261201", today=lambda: date(2026, 12, 21))
    runtime = client.app.state.runtime
    runtime.ask = AskService(
        service,
        recalls,
        limiter,
        llm_builder=(lambda: Llm(responses)) if responses is not None else None,
    )
    runtime.compare = CompareService(service)
    runtime.recalls = recalls
    return client


def test_health_tells_which_features_exist(tmp_path: Path) -> None:
    body = with_features(tmp_path).get("/health").json()
    assert body["ask_enabled"] and body["compare_enabled"] and body["recall_enabled"]
    bare = make_client(tmp_path, tmp_path / "t.sqlite")[0].get("/health").json()
    assert not (bare["ask_enabled"] or bare["compare_enabled"] or bare["recall_enabled"])


def test_ask_answers_with_a_notice_and_reports_the_fallback(tmp_path: Path) -> None:
    body = with_features(tmp_path).post("/ask", json={"question": "두 제품 비교해 줘"}).json()

    assert body["reply"]["intent"] == "compare"
    assert body["reply"]["medical_notice"] == ASK_MEDICAL_NOTICE
    assert body["fallback_reason"] == "no_key"


def test_compare_and_recalls(tmp_path: Path) -> None:
    client = with_features(tmp_path)

    compared = client.post("/compare", json={"text_a": TEXT, "text_b": "정제수, 메탄올"}).json()
    found = client.get("/recalls", params={"name": "가상 크림"}).json()

    assert [i["name"] for i in compared["only_a"]] == ["페녹시에탄올"]
    assert found["open_count"] == 1 and len(found["result"]["candidates"]) == 1
    assert client.get("/recalls").json()["result"] is None


def test_features_that_are_off_answer_503(tmp_path: Path) -> None:
    client = make_client(tmp_path, make_db(tmp_path / "t.sqlite"))[0]

    for response in (
        client.post("/ask", json={"question": "안녕"}),
        client.post("/compare", json={"text_a": "a", "text_b": "b"}),
        client.get("/recalls"),
    ):
        assert response.status_code == 503


def test_bad_bodies_are_rejected_without_echoing_the_input(tmp_path: Path) -> None:
    client = with_features(tmp_path)

    response = client.post("/ask", json={"question": "비밀질문", "extra": 1})

    assert response.status_code == 422 and "비밀질문" not in response.text
    assert client.post("/ask", json={"question": " "}).status_code == 400


def test_the_http_runtime_offers_the_same_calls(tmp_path: Path) -> None:
    remote = build_remote_runtime(
        FlipFactApiClient("http://api.test", http=with_features(tmp_path))
    )

    asked = remote.ask.ask("페녹시에탄올이 뭐야", label_text=TEXT, session_id=None)
    compared = remote.compare.compare(TEXT, "정제수", Profile())
    found = remote.recalls.lookup("가상 크림")

    assert asked.focus == ["페녹시에탄올"] and asked.reply.medical_notice == ASK_MEDICAL_NOTICE
    assert "메탄올" in [i.name for i in compared.only_a]
    assert found.result is not None and found.total == 1
    with pytest.raises(InvalidRequestError):
        remote.ask.ask(" ", session_id=None)
