"""API 테스트: FastAPI TestClient + FakeLLM·FakeVision. 실제 호출 없음."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from fakes_agent import GOOD, RULES, TEXT, jpeg_bytes, make_deps, make_retriever, supported
from flipfact.api.main import Runtime, create_app
from flipfact.clients.llm import FakeLLM
from flipfact.clients.vision_llm import FakeVision
from flipfact.ingest.db import SCHEMA
from flipfact.regulation.checker import RuleChecker
from flipfact.service.factory import make_service_factory
from flipfact.service.guarded import GuardedAnalysis
from flipfact.service.ingredients import SqliteIngredientReader
from flipfact.service.limits import KST, UsageLimiter, UsageLimits

HAIKU = "claude-haiku-5-5"
SESSION = {"X-Session-Id": "session-abcdef12"}


def priced(llm: FakeLLM) -> FakeLLM:
    llm.model = HAIKU
    return llm


def make_db(path: Path) -> Path:
    """작은 성분 DB 한 벌. 다른 테스트 파일도 이 함수를 쓴다(픽스처를 임포트하지 않으려고)."""
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.execute(
        "insert into ingredients values "
        "('i1','페녹시에탄올','Phenoxyethanol','122-99-6',NULL,0,'[]')"
    )
    conn.execute("insert into ingredient_cas values ('i1', '122-99-6')")
    for key, value in [("snapshot", "20261215"), ("notice_no", "고시 제2026-19호"),
                       ("effective_date", "2026-03-18"), ("ingredients", "1")]:  # fmt: skip
        conn.execute("insert into build_meta values (?, ?)", (key, value))
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return make_db(tmp_path / "t.sqlite")


def make_client(
    tmp_path: Path,
    db_path: Path,
    *,
    llm_responses=(GOOD,),  # type: ignore[no-untyped-def]
    limits: UsageLimits | None = None,
    llm: bool = True,
    vision: bool = True,
) -> tuple[TestClient, UsageLimiter]:
    base = make_deps(make_retriever(tmp_path), None)
    factory = make_service_factory(
        base,
        llm_builder=(lambda: priced(FakeLLM(llm_responses))) if llm else None,
        judge_builder=(lambda: priced(FakeLLM([supported(0, 1)] * 3))) if llm else None,
        vision_builder=(lambda: FakeVision([TEXT] * 5, model=HAIKU)) if vision else None,
    )
    limiter = UsageLimiter(
        limits or UsageLimits(), now=lambda: datetime(2026, 12, 21, 12, tzinfo=KST)
    )
    checker = RuleChecker(RULES, master_names={"i1": "페녹시에탄올"})
    reader = SqliteIngredientReader(db_path, checker)
    runtime = Runtime(
        analysis=GuardedAnalysis(limiter, factory),
        limiter=limiter,
        ingredients=reader,
        data_info=reader.data_info(),
        llm_enabled=llm,
        photo_enabled=vision,
    )
    return TestClient(create_app(runtime)), limiter


@pytest.fixture
def client(tmp_path: Path, db_path: Path) -> TestClient:
    return make_client(tmp_path, db_path)[0]


def error_code(response) -> str:  # type: ignore[no-untyped-def]
    return response.json()["error"]["code"]


# --- /health ----


def test_health_reports_status_features_and_the_data_date(client: TestClient) -> None:
    body = client.get("/health").json()

    assert body["status"] == "ok"
    assert body["llm_enabled"] is True and body["photo_enabled"] is True
    assert body["data"] == {
        "snapshot": "20261215", "notice_no": "고시 제2026-19호",
        "effective_date": "2026-03-18", "ingredients": 1,
    }  # fmt: skip


# --- /usage ----


def test_usage_without_a_session_header_has_no_session_limit(client: TestClient) -> None:
    body = client.get("/usage").json()

    assert body["daily_remaining"] == 100 and body["daily_photo_remaining"] == 20
    assert body["session_remaining"] is None and body["session_photo_remaining"] is None
    assert "spent_usd" not in body and "daily_cost_usd" not in body  # 지출액은 알리지 않는다


def test_usage_with_a_session_header_shows_the_session_counts(client: TestClient) -> None:
    body = client.get("/usage", headers=SESSION).json()

    assert body["session_remaining"] == 5 and body["session_photo_remaining"] == 2


def test_usage_follows_an_analysis_and_matches_the_analyze_response(client: TestClient) -> None:
    analyzed = client.post("/analyze", json={"text": TEXT}, headers=SESSION).json()["usage"]

    assert client.get("/usage", headers=SESSION).json() == analyzed
    # 다른 세션은 하루 전체만 줄어 있다
    other = client.get("/usage", headers={"X-Session-Id": "other-session-12"}).json()
    assert other["daily_remaining"] == 99 and other["session_remaining"] == 5


def test_usage_does_not_count_as_a_use(client: TestClient) -> None:
    for _ in range(3):
        client.get("/usage", headers=SESSION)

    assert client.get("/usage", headers=SESSION).json()["daily_remaining"] == 100


def test_usage_rejects_a_malformed_session_id(client: TestClient) -> None:
    response = client.get("/usage", headers={"X-Session-Id": "short"})

    assert response.status_code == 400 and error_code(response) == "bad_session_id"


# --- /analyze (텍스트) ----


def test_analyze_text_json_returns_the_report_and_remaining_usage(client: TestClient) -> None:
    response = client.post("/analyze", json={"text": TEXT}, headers=SESSION)

    assert response.status_code == 200
    body = response.json()
    assert body["report"]["claims"] and body["report"]["evidence"]
    assert body["degraded_reason"] is None
    assert body["usage"]["session_remaining"] == 4 and body["usage"]["daily_remaining"] == 99
    assert "spent_usd" not in body["usage"]  # 서비스의 지출액은 밖에 알리지 않는다


def test_profile_and_mode_are_accepted_in_json(client: TestClient) -> None:
    response = client.post(
        "/analyze",
        json={"text": TEXT, "mode": "deterministic",
              "profile": {"pregnant_or_nursing": True, "allergies": ["메탄올"]}},
    )  # fmt: skip

    notes = response.json()["report"]["profile_notes"]
    assert response.status_code == 200 and any("임신·수유" in n for n in notes)
    assert response.json()["report"]["claims"] == []  # deterministic: LLM 설명 없음


def test_unknown_json_fields_are_rejected(client: TestClient) -> None:
    response = client.post("/analyze", json={"text": TEXT, "image_bytes": "AAAA"})

    assert response.status_code == 422 and error_code(response) == "invalid_request"


# --- 세션 id ----


def test_without_a_session_header_only_daily_limits_apply(tmp_path: Path, db_path: Path) -> None:
    client, _ = make_client(
        tmp_path, db_path, llm_responses=[GOOD] * 4, limits=UsageLimits(session_total=1)
    )

    results = [client.post("/analyze", json={"text": TEXT}).json() for _ in range(3)]

    assert [r["degraded_reason"] for r in results] == [None, None, None]  # 세션 한도 1에 안 걸린다
    assert results[0]["usage"]["session_remaining"] is None


def test_session_limit_applies_when_the_header_is_sent(tmp_path: Path, db_path: Path) -> None:
    client, _ = make_client(tmp_path, db_path, limits=UsageLimits(session_total=1))

    first = client.post("/analyze", json={"text": TEXT}, headers=SESSION).json()
    second = client.post("/analyze", json={"text": TEXT}, headers=SESSION).json()

    assert first["degraded_reason"] is None
    assert second["degraded_reason"] == "session_limit" and second["report"]["claims"] == []


@pytest.mark.parametrize("value", ["short", "x" * 65, "공백 있음-12345678", "a b c d e f g h"])
def test_malformed_session_ids_are_rejected(client: TestClient, value: str) -> None:
    response = client.post(
        "/analyze",
        json={"text": TEXT},
        headers={"X-Session-Id": value.encode("utf-8")},  # type: ignore[dict-item]
    )

    assert response.status_code == 400 and error_code(response) == "bad_session_id"


# --- 사진 ----


def test_analyze_photo_multipart_with_profile(client: TestClient) -> None:
    response = client.post(
        "/analyze",
        files={"image": ("label.jpg", jpeg_bytes((300, 200)), "image/jpeg")},
        data={"pregnant_or_nursing": "true", "allergies": ["페녹시에탄올", "메탄올"]},
        headers=SESSION,
    )

    assert response.status_code == 200
    report = response.json()["report"]
    assert report["analysis"]["tokens"] and any("임신·수유" in n for n in report["profile_notes"])
    assert response.json()["usage"]["session_photo_remaining"] == 1


def test_a_large_photo_never_touches_the_disk(client: TestClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import random

    rng = random.Random(1)
    noisy = Image.new("RGB", (1400, 1400))
    noisy.putdata([tuple(rng.randrange(256) for _ in range(3)) for _ in range(1400 * 1400)])
    import io

    buffer = io.BytesIO()
    noisy.save(buffer, "JPEG", quality=95)
    payload = buffer.getvalue()
    assert 1_200_000 < len(payload) < 8 * 1024 * 1024  # 스풀 기본값(1MB)을 넘는 크기

    def forbidden(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("업로드를 임시 파일로 썼다")

    for name in ("NamedTemporaryFile", "TemporaryFile", "mkstemp"):
        monkeypatch.setattr(tempfile, name, forbidden)

    response = client.post("/analyze", files={"image": ("big.jpg", payload, "image/jpeg")})

    assert response.status_code == 200


def test_photo_over_the_session_limit_is_denied_with_429(tmp_path: Path, db_path: Path) -> None:
    client, _ = make_client(tmp_path, db_path, limits=UsageLimits(session_photo=1))
    upload = {"image": ("a.jpg", jpeg_bytes(), "image/jpeg")}
    client.post("/analyze", files=upload, headers=SESSION)

    response = client.post("/analyze", files=upload, headers=SESSION)

    assert response.status_code == 429 and error_code(response) == "photo_session_limit"
    assert "Retry-After" not in response.headers  # 기다린다고 풀리는 한도가 아니다


def test_daily_photo_limit_tells_when_to_retry(tmp_path: Path, db_path: Path) -> None:
    client, _ = make_client(tmp_path, db_path, limits=UsageLimits(daily_photo=1))
    upload = {"image": ("a.jpg", jpeg_bytes(), "image/jpeg")}
    client.post("/analyze", files=upload)

    response = client.post("/analyze", files=upload)

    assert response.status_code == 429 and error_code(response) == "photo_daily_limit"
    assert int(response.headers["Retry-After"]) == 12 * 3600  # KST 12:00 → 다음 자정까지 12시간


def test_photo_is_unavailable_when_vision_is_off(tmp_path: Path, db_path: Path) -> None:
    client, _ = make_client(tmp_path, db_path, vision=False)

    response = client.post("/analyze", files={"image": ("a.jpg", jpeg_bytes(), "image/jpeg")})

    assert response.status_code == 503 and error_code(response) == "photo_unavailable"


# --- 잘못된 요청과 통일된 에러 형식 ----


@pytest.mark.parametrize(
    ("kwargs", "status", "code"),
    [
        ({"json": {}}, 400, "no_input"),
        ({"json": {"text": "   "}}, 400, "empty_text"),
        ({"json": {"text": "가" * 6000}}, 413, "text_too_long"),
        ({"files": {"image": ("x.jpg", b"not an image", "image/jpeg")}}, 400, "bad_image"),
        ({"json": {"text": TEXT, "profile": {"allergies": ["a"] * 11}}}, 400, "bad_profile"),
        ({"json": {"text": TEXT, "mode": "turbo"}}, 422, "invalid_request"),
        (
            {"content": b"hello", "headers": {"Content-Type": "text/plain"}},
            415,
            "unsupported_media_type",
        ),
    ],
)
def test_bad_requests_use_the_unified_error_format(
    client: TestClient, kwargs: dict, status: int, code: str
) -> None:
    response = client.post("/analyze", **kwargs)

    assert response.status_code == status
    assert set(response.json()) == {"error"} and set(response.json()["error"]) >= {
        "code",
        "message",
    }
    assert error_code(response) == code


def test_validation_errors_do_not_echo_the_users_input(client: TestClient) -> None:
    secret = "내 비밀 입력 문장"
    bad_json = client.post("/analyze", json={"text": TEXT, "mode": secret})
    fields = {"text": (None, TEXT), "mode": (None, secret)}  # files=로 보내야 멀티파트가 된다
    bad_form = client.post("/analyze", files=fields)

    assert bad_json.status_code == bad_form.status_code == 422
    assert secret not in bad_json.text and secret not in bad_form.text


def test_oversized_request_is_rejected_before_it_is_read(client: TestClient) -> None:
    response = client.post(
        "/analyze",
        content=b"x",
        headers={
            "Content-Type": "application/json",
            "Content-Length": str(9 * 1024 * 1024 + 500_000),
        },
    )

    assert response.status_code == 413 and error_code(response) == "request_too_large"


def test_unknown_route_and_wrong_method_also_use_the_error_format(client: TestClient) -> None:
    assert error_code(client.get("/nope")) == "not_found"
    wrong = client.get("/analyze")
    assert wrong.status_code == 405 and error_code(wrong) == "method_not_allowed"


def test_unexpected_errors_become_500_without_internals(tmp_path: Path, db_path: Path) -> None:
    client, _ = make_client(
        tmp_path, db_path, llm_responses=[]
    )  # 응답이 없다: FakeLLMExhaustedError는 LLM 실패로 처리되지 않는다
    client = TestClient(client.app, raise_server_exceptions=False)

    response = client.post("/analyze", json={"text": TEXT})

    assert response.status_code == 500 and error_code(response) == "internal_error"
    assert "Traceback" not in response.text and "FakeLLM" not in response.text


# --- /ingredients/{id} ----


def test_ingredient_detail_returns_master_data_and_rules(client: TestClient) -> None:
    response = client.get("/ingredients/i1")

    assert response.status_code == 200
    body = response.json()
    assert body["name_ko"] == "페녹시에탄올" and body["cas"] == ["122-99-6"]
    assert body["regulation"][0]["source_id"] == "고시 별표 2 #1"


def test_unknown_ingredient_is_404(client: TestClient) -> None:
    response = client.get("/ingredients/nope")

    assert response.status_code == 404 and error_code(response) == "ingredient_not_found"


# --- /analyze/stream (SSE) ----


def sse_events(response) -> list[tuple[str, dict]]:  # type: ignore[no-untyped-def]
    events, name = [], ""
    for line in response.iter_lines():
        if line.startswith("event:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            events.append((name, json.loads(line.split(":", 1)[1])))
    return events


def test_stream_sends_progress_then_the_result(client: TestClient) -> None:
    with client.stream("POST", "/analyze/stream", json={"text": TEXT}, headers=SESSION) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = sse_events(response)

    names = [n for n, _ in events]
    assert names[:-1] == ["progress"] * (len(names) - 1) and names[-1] == "result"
    assert [d["node"] for n, d in events if n == "progress"][:2] == ["guard", "extract"]
    final = events[-1][1]
    assert final["report"]["claims"] and final["usage"]["session_remaining"] == 4


def test_stream_result_reports_spend_after_settlement(tmp_path: Path, db_path: Path) -> None:
    client, limiter = make_client(tmp_path, db_path)

    with client.stream("POST", "/analyze/stream", json={"text": TEXT}, headers=SESSION) as response:
        events = sse_events(response)

    assert events[-1][0] == "result"
    assert limiter.usage(SESSION["X-Session-Id"]).spent_usd > 0  # 끝난 뒤 정산됐다


def test_errors_before_the_stream_starts_are_normal_error_responses(client: TestClient) -> None:
    response = client.post("/analyze/stream", json={})

    assert response.status_code == 400 and error_code(response) == "no_input"
    assert response.headers["content-type"].startswith("application/json")


def test_stream_limit_denial_is_a_429_not_an_event(tmp_path: Path, db_path: Path) -> None:
    client, _ = make_client(tmp_path, db_path, limits=UsageLimits(session_photo=0))

    response = client.post(
        "/analyze/stream", files={"image": ("a.jpg", jpeg_bytes(), "image/jpeg")}, headers=SESSION
    )

    assert response.status_code == 429


def test_stream_failure_midway_is_an_error_event_without_internals(
    tmp_path: Path, db_path: Path
) -> None:
    client, _ = make_client(tmp_path, db_path, llm_responses=[])
    client = TestClient(client.app, raise_server_exceptions=False)

    with client.stream("POST", "/analyze/stream", json={"text": TEXT}) as response:
        events = sse_events(response)

    assert events[-1][0] == "error" and events[-1][1]["error"]["code"] == "internal_error"
    assert "FakeLLM" not in json.dumps(events, ensure_ascii=False)


def test_module_level_app_exists_and_builds_nothing_until_it_starts() -> None:
    from flipfact.api.main import app

    assert {"/analyze", "/analyze/stream", "/health", "/ingredients/{ingredient_id}"} <= {
        r.path for r in app.routes
    }
