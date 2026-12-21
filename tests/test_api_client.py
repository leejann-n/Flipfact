"""API 클라이언트(UI의 HTTP 모드). 가짜 전송(MockTransport)과 진짜 FastAPI 앱(TestClient)만 쓴다.

실제 서버·네트워크·LLM 호출은 없다. 직접 모드와 HTTP 모드가 같은 결과를 내는지 비교한다.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from fakes_agent import TEXT, jpeg_bytes
from flipfact import config
from flipfact.api.remote import RemoteAnalysis, RemoteUsage, build_remote_runtime
from flipfact.clients.flipfact_api import ApiUnavailableError, FlipFactApiClient
from flipfact.demo.examples import load_examples
from flipfact.service.limits import LimitExceededError
from flipfact.service.models import (
    AnalysisRequest,
    InvalidRequestError,
    Profile,
    ProgressEvent,
    ResultEvent,
)
from test_api import SESSION, make_client, make_db

URL = "http://api.test"
ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_REPORT = load_examples(ROOT / config.DEMO_DIR / "examples")[0].report.model_dump(
    mode="json"
)
SECRET_TEXT = "아주비밀스러운성분표문장"


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return make_db(tmp_path / "t.sqlite")


def sse(*events: tuple[str, str]) -> bytes:
    return "".join(f"event: {n}\ndata: {d}\n\n" for n, d in events).encode()


PROGRESS = ProgressEvent(node="extract", label="성분 읽기").model_dump_json()


def result_json(report: dict | None = None, degraded: str | None = None) -> str:
    body = {
        "report": report if report is not None else EXAMPLE_REPORT,
        "degraded_reason": degraded,
        "usage": {
            "day": "2026-12-21", "daily_remaining": 99, "daily_photo_remaining": 20,
            "session_remaining": 4, "session_photo_remaining": 2,
        },
    }  # fmt: skip
    return json.dumps(body)


def client_with(handler) -> FlipFactApiClient:  # type: ignore[no-untyped-def]
    return FlipFactApiClient(URL, http=httpx.Client(transport=httpx.MockTransport(handler)))


def drain(
    client: FlipFactApiClient, request: AnalysisRequest, session: str | None = "sess-12345678"
):  # type: ignore[no-untyped-def]
    return list(client.stream(request, session))


# --- 요청 모양 ----


def test_text_request_is_sent_as_json_with_the_session_header() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(url=str(request.url), headers=request.headers, body=json.loads(request.content))
        return httpx.Response(200, content=sse(("result", result_json())))

    drain(
        client_with(handler),
        AnalysisRequest(
            text="정제수, 메탄올",
            question="임신 중 써도 돼?",
            profile=Profile(pregnant_or_nursing=True, allergies=["리날룰"]),
            mode="deterministic",
        ),
    )

    assert seen["url"] == f"{URL}/analyze/stream"
    assert seen["headers"]["x-session-id"] == "sess-12345678"
    assert seen["headers"]["content-type"] == "application/json"
    assert seen["body"] == {
        "text": "정제수, 메탄올", "question": "임신 중 써도 돼?", "mode": "deterministic",
        "profile": {"pregnant_or_nursing": True, "allergies": ["리날룰"]},
    }  # fmt: skip


def test_no_session_header_is_sent_without_a_session_id() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["headers"] = request.headers
        return httpx.Response(200, content=sse(("result", result_json())))

    drain(client_with(handler), AnalysisRequest(text="a"), session=None)

    assert "x-session-id" not in seen["headers"]


def test_photo_request_is_sent_as_multipart_with_the_profile_fields() -> None:
    seen: dict = {}
    photo = jpeg_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(ctype=request.headers["content-type"], body=request.content)
        return httpx.Response(200, content=sse(("result", result_json())))

    drain(
        client_with(handler),
        AnalysisRequest(
            image_bytes=photo,
            profile=Profile(pregnant_or_nursing=True, allergies=["리날룰", "메탄올"]),
        ),
    )

    assert seen["ctype"].startswith("multipart/form-data")
    assert photo in seen["body"] and b'name="pregnant_or_nursing"' in seen["body"]
    assert seen["body"].count(b'name="allergies"') == 2


# --- 이벤트 읽기 ----


def test_progress_and_result_events_become_service_events() -> None:
    body = sse(("progress", PROGRESS), ("result", result_json(degraded="daily_limit")))

    events = drain(
        client_with(lambda r: httpx.Response(200, content=body)), AnalysisRequest(text="a")
    )

    assert isinstance(events[0], ProgressEvent) and events[0].label == "성분 읽기"
    assert isinstance(events[1], ResultEvent) and events[1].degraded_reason == "daily_limit"


def test_events_split_across_network_chunks_are_still_read() -> None:
    raw = sse(("progress", PROGRESS), ("result", result_json()))
    chunks = [raw[i : i + 7] for i in range(0, len(raw), 7)]  # 줄 중간에서 끊긴다

    events = drain(
        client_with(lambda r: httpx.Response(200, content=iter(chunks))), AnalysisRequest(text="a")
    )

    assert [type(e).__name__ for e in events] == ["ProgressEvent", "ResultEvent"]


def test_the_last_usage_is_remembered_from_the_result_event() -> None:
    body = sse(("result", result_json()))
    api = client_with(lambda r: httpx.Response(200, content=body))

    drain(api, AnalysisRequest(text="a"))

    assert api.last_usage is not None and api.last_usage.daily_remaining == 99


def test_stream_ending_without_a_result_is_an_error() -> None:
    body = sse(("progress", PROGRESS))

    with pytest.raises(ApiUnavailableError):
        drain(client_with(lambda r: httpx.Response(200, content=body)), AnalysisRequest(text="a"))


def test_an_error_event_midway_becomes_an_error_without_the_servers_detail() -> None:
    error = json.dumps({"error": {"code": "internal_error", "message": "분석 중 문제가 생겼다."}})
    body = sse(("progress", PROGRESS), ("error", error))

    with pytest.raises(ApiUnavailableError) as caught:
        drain(client_with(lambda r: httpx.Response(200, content=body)), AnalysisRequest(text="a"))

    assert caught.value.code == "internal_error"


def test_closing_the_stream_early_closes_the_connection() -> None:
    closed: list[bool] = []

    class Body(httpx.SyncByteStream):
        def __iter__(self):  # type: ignore[no-untyped-def]
            yield sse(("progress", PROGRESS))
            yield sse(("result", result_json()))

        def close(self) -> None:
            closed.append(True)

    api = client_with(lambda r: httpx.Response(200, stream=Body()))
    stream = api.stream(AnalysisRequest(text="a"), "sess-12345678")
    next(stream)
    stream.close()

    assert closed == [True]


# --- 오류 ---


def error_response(status: int, code: str, message: str = "서버가 정한 문구") -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message}})


def test_limit_denials_keep_their_code_and_message() -> None:
    api = client_with(lambda r: error_response(429, "photo_daily_limit", "오늘 사진 한도"))

    with pytest.raises(LimitExceededError) as caught:
        api.stream(AnalysisRequest(image_bytes=jpeg_bytes()), "sess-12345678")

    assert caught.value.code == "photo_daily_limit" and caught.value.message == "오늘 사진 한도"


def test_a_very_long_server_message_is_cut_before_it_reaches_the_screen() -> None:
    api = client_with(lambda r: error_response(429, "photo_daily_limit", "가" * 5000))

    with pytest.raises(LimitExceededError) as caught:
        api.stream(AnalysisRequest(image_bytes=jpeg_bytes()), "sess-12345678")

    assert len(caught.value.message) == config.API_CLIENT_MAX_ERROR_CHARS


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, "no_input"),
        (413, "text_too_long"),
        (422, "invalid_request"),
        (503, "photo_unavailable"),
    ],
)
def test_input_problems_become_invalid_request_errors(status: int, code: str) -> None:
    api = client_with(lambda r: error_response(status, code, "고칠 수 있는 입력 문제"))

    with pytest.raises(InvalidRequestError) as caught:
        api.stream(AnalysisRequest(text="a"), "sess-12345678")

    assert caught.value.code == code and caught.value.message == "고칠 수 있는 입력 문제"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={"error": {"code": "internal_error", "message": "내부"}}),
        httpx.Response(502, text="<html>bad gateway</html>"),
        httpx.Response(200, content=b"event: result\ndata: {not json}\n\n"),
    ],
)
def test_server_failures_and_garbage_are_unavailable_errors(response: httpx.Response) -> None:
    api = client_with(lambda r: response)

    with pytest.raises(ApiUnavailableError):
        drain(api, AnalysisRequest(text="a"))


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout])
def test_connection_failures_do_not_leak_the_url_or_the_users_text(failure) -> None:  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        raise failure(f"boom {request.url} {SECRET_TEXT}")

    api = client_with(handler)

    with pytest.raises(ApiUnavailableError) as caught:
        drain(api, AnalysisRequest(text=SECRET_TEXT))

    shown = f"{caught.value} {caught.value!r} {caught.value.__cause__!r}"
    assert SECRET_TEXT not in shown and "api.test" not in shown
    # 원인 예외(주소·입력이 든 httpx 오류)를 이어 붙이지 않는다: 트레이스백에도 나오지 않게
    assert caught.value.__cause__ is None and caught.value.__suppress_context__ is True


@pytest.mark.parametrize(
    "bad", ["", "ftp://x", "api.test", "http://", "javascript:1", "http://a b"]
)
def test_only_http_and_https_base_urls_are_accepted(bad: str) -> None:
    with pytest.raises(ValueError):
        FlipFactApiClient(bad)


def test_a_trailing_slash_in_the_base_url_is_ignored() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=sse(("result", result_json())))

    drain(
        FlipFactApiClient(URL + "/", http=httpx.Client(transport=httpx.MockTransport(handler))),
        AnalysisRequest(text="a"),
    )

    assert seen == [f"{URL}/analyze/stream"]


# --- health·usage ----


def test_health_and_usage_are_read_from_the_api() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={"status": "ok", "llm_enabled": False, "photo_enabled": False,
                      "data": {"snapshot": "20261215", "notice_no": "고시 제2026-19호",
                               "effective_date": "2026-03-18", "ingredients": 1}},
            )  # fmt: skip
        assert request.headers["x-session-id"] == "sess-12345678"
        return httpx.Response(
            200,
            json={"day": "2026-12-21", "daily_remaining": 7, "daily_photo_remaining": 3,
                  "session_remaining": 2, "session_photo_remaining": 1},
        )  # fmt: skip

    api = client_with(handler)

    assert api.health().llm_enabled is False and api.health().data.snapshot == "20261215"  # type: ignore[union-attr]
    assert api.usage("sess-12345678").daily_remaining == 7


# --- 진짜 FastAPI 앱과의 동등성 (직접 모드 ↔ HTTP 모드) ----


def pair(tmp_path: Path, db_path: Path, **options):  # type: ignore[no-untyped-def]
    """같은 설정의 서버 둘: 직접 호출용과 HTTP로 부를 것(각자 한도 계산기가 따로다)."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    direct_client, direct_limiter = make_client(tmp_path / "a", db_path, **options)
    http_client, _ = make_client(tmp_path / "b", db_path, **options)
    runtime = direct_client.app.state.runtime
    remote = FlipFactApiClient(URL, http=http_client)
    return runtime, remote


def events_of(analysis, request: AnalysisRequest, session: str):  # type: ignore[no-untyped-def]
    return [e.model_dump(mode="json") for e in analysis.stream(request, session)]


@pytest.mark.parametrize("mode", ["full", "deterministic"])
def test_http_mode_gives_the_same_events_as_direct_mode(
    tmp_path: Path, db_path: Path, mode: str
) -> None:
    runtime, remote = pair(tmp_path, db_path)
    request = AnalysisRequest(
        text=TEXT,
        mode=mode,
        profile=Profile(pregnant_or_nursing=True, allergies=["메탄올"]),  # type: ignore[arg-type]
    )

    direct = events_of(runtime.analysis, request, SESSION["X-Session-Id"])
    over_http = events_of(RemoteAnalysis(remote), request, SESSION["X-Session-Id"])

    assert over_http == direct and over_http[-1]["kind"] == "result"


def test_http_mode_reports_the_same_remaining_usage(tmp_path: Path, db_path: Path) -> None:
    runtime, remote = pair(tmp_path, db_path)
    session = SESSION["X-Session-Id"]
    request = AnalysisRequest(text=TEXT)

    runtime.analysis.run(request, session)
    RemoteAnalysis(remote).run(request, session)

    direct, over_http = runtime.limiter.usage(session), RemoteUsage(remote).usage(session)
    assert (over_http.daily_remaining, over_http.session_remaining) == (
        direct.daily_remaining,
        direct.session_remaining,
    )
    assert over_http.daily_photo_remaining == direct.daily_photo_remaining


def test_a_photo_goes_through_http_and_is_read_by_the_server(tmp_path: Path, db_path: Path) -> None:
    runtime, remote = pair(tmp_path, db_path)
    request = AnalysisRequest(image_bytes=jpeg_bytes())

    direct = events_of(runtime.analysis, request, SESSION["X-Session-Id"])
    over_http = events_of(RemoteAnalysis(remote), request, SESSION["X-Session-Id"])

    assert over_http == direct


def test_the_servers_limit_denial_reaches_the_caller_as_the_same_exception(
    tmp_path: Path, db_path: Path
) -> None:
    from flipfact.service.limits import UsageLimits

    runtime, remote = pair(tmp_path, db_path, limits=UsageLimits(session_photo=1))
    request = AnalysisRequest(image_bytes=jpeg_bytes())
    session = SESSION["X-Session-Id"]
    RemoteAnalysis(remote).run(request, session)
    runtime.analysis.run(request, session)

    with pytest.raises(LimitExceededError) as direct:
        runtime.analysis.stream(request, session)
    with pytest.raises(LimitExceededError) as over_http:
        RemoteAnalysis(remote).stream(request, session)

    assert (over_http.value.code, over_http.value.message) == (
        direct.value.code,
        direct.value.message,
    )


def test_the_runtime_is_built_from_the_servers_health(tmp_path: Path, db_path: Path) -> None:
    _, remote = pair(tmp_path, db_path, llm=False, vision=False)

    runtime = build_remote_runtime(remote)

    assert runtime.llm_enabled is False and runtime.photo_enabled is False
    assert runtime.data_info is not None and runtime.data_info.snapshot == "20261215"
    assert runtime.limiter.usage("sess-12345678").daily_remaining == 100


def test_building_the_runtime_fails_clearly_when_the_server_is_down() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(ApiUnavailableError):
        build_remote_runtime(client_with(down))
