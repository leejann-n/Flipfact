"""UI의 HTTP 모드(`FLIPFACT_API_URL`). 가짜 LLM과 진짜 FastAPI 앱(TestClient)만 쓴다.

실제 호출은 없다.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from fakes_agent import TEXT
from flipfact.api.remote import RemoteRuntime, build_remote_runtime
from flipfact.clients.flipfact_api import ApiUnavailableError, FlipFactApiClient
from flipfact.config import Settings
from test_api import make_client, make_db
from test_ui_page import position, script, texts

URL = "http://api.test"
SECRET_TEXT = "아주비밀스러운성분표문장"


@pytest.fixture
def server(tmp_path: Path) -> TestClient:
    return make_client(tmp_path, make_db(tmp_path / "t.sqlite"))[0]


class FlakyHttp:
    """진짜 앱 앞에 서서, 필요하면 연결을 끊거나 분석 요청에 정해 둔 응답을 돌려주는 전송 대리인."""

    def __init__(self, inner: TestClient) -> None:
        self.inner = inner
        self.down = False
        self.analyze_response: httpx.Response | None = None

    def build_request(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        return self.inner.build_request(*args, **kwargs)

    def send(self, request, stream: bool = False):  # type: ignore[no-untyped-def]
        if self.down:
            raise httpx.ConnectError(f"refused {request.url} {SECRET_TEXT}")
        if self.analyze_response is not None and request.url.path == "/analyze/stream":
            return self.analyze_response
        return self.inner.send(request, stream=stream)


def remote_runtime(client) -> RemoteRuntime:  # type: ignore[no-untyped-def]
    return build_remote_runtime(FlipFactApiClient(URL, http=client))


def start(runtime) -> AppTest:  # type: ignore[no-untyped-def]
    return AppTest.from_function(script, kwargs={"runtime": runtime}, default_timeout=30).run()


def analyze(at: AppTest, text: str = TEXT) -> AppTest:
    at.text_area(key="live_text").set_value(text)
    return at.button(key="live_run").click().run()


def live_body(at: AppTest) -> str:
    return " ".join(texts(at.markdown) + texts(at.caption) + texts(at.info) + texts(at.warning))


# --- 설정과 런타임 선택 ----


def test_the_api_url_setting_is_read_from_the_environment_name() -> None:
    assert Settings(_env_file=None, FLIPFACT_API_URL="http://127.0.0.1:8000").api_url == (  # type: ignore[call-arg]
        "http://127.0.0.1:8000"
    )
    assert Settings(_env_file=None).api_url is None


def test_the_runtime_is_remote_only_when_the_api_url_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from flipfact.ui import page

    built: list[object] = []
    monkeypatch.setattr(page, "FlipFactApiClient", lambda url: ("client", url))
    monkeypatch.setattr(page, "build_remote_runtime", lambda c: built.append(c) or "remote")
    monkeypatch.setattr("flipfact.api.runtime.build_runtime", lambda: "direct")

    monkeypatch.setattr(page, "_api_url", lambda: "http://127.0.0.1:8000")
    assert page.create_runtime() == "remote" and built == [("client", "http://127.0.0.1:8000")]

    monkeypatch.setattr(page, "_api_url", lambda: None)
    assert page.create_runtime() == "direct"


# --- HTTP 모드 화면 ----


def test_remote_mode_shows_the_same_page_features_as_the_server_reports(
    server: TestClient,
) -> None:
    at = start(remote_runtime(server))

    assert not at.exception
    body = live_body(at)
    assert "오늘 남은 분석 100회 (사진 20회) · 이 화면 5회 (사진 2회)" in body  # /usage에서 온다
    assert "데이터 기준일 `20261215`" in body  # /health에서 온다


def test_remote_mode_analysis_shows_progress_the_report_and_the_new_usage(
    server: TestClient,
) -> None:
    at = analyze(start(remote_runtime(server)))

    assert not at.exception and not at.error
    body = live_body(at)
    assert "오늘 남은 분석 99회 (사진 20회) · 이 화면 4회 (사진 2회)" in body
    assert 'id="live-card-0"' in body and "AI 설명" in body


def test_remote_and_direct_modes_render_the_same_page(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    direct_client, _ = make_client(tmp_path / "a", make_db(tmp_path / "a" / "t.sqlite"))
    http_client, _ = make_client(tmp_path / "b", make_db(tmp_path / "b" / "t.sqlite"))

    direct = analyze(start(direct_client.app.state.runtime))
    remote = analyze(start(remote_runtime(http_client)))

    assert texts(remote.markdown) == texts(direct.markdown)
    assert texts(remote.caption) == texts(direct.caption)
    assert texts(remote.subheader) == texts(direct.subheader)


def test_remote_mode_without_an_llm_says_so(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path, make_db(tmp_path / "t.sqlite"), llm=False, vision=False)

    at = start(remote_runtime(client))

    assert any("AI 설명 없이" in i.value for i in at.info)
    assert at.radio(key="input_mode").set_value("사진").run().warning  # 사진 불가 안내


def test_a_limit_denial_from_the_server_is_shown_as_a_warning(server: TestClient) -> None:
    http = FlakyHttp(server)
    http.analyze_response = httpx.Response(
        429, json={"error": {"code": "daily_limit", "message": "오늘 한도를 모두 썼다."}}
    )

    at = analyze(start(remote_runtime(http)))

    assert not at.exception and "오늘 한도를 모두 썼다." in texts(at.warning)


# --- 서버가 없을 때 ----


def test_when_the_server_is_down_at_start_the_page_explains_and_does_not_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down() -> RemoteRuntime:
        raise ApiUnavailableError("connection_failed")

    monkeypatch.setattr("flipfact.ui.page.default_runtime", down)

    at = AppTest.from_function(_no_runtime_script, default_timeout=30).run()

    assert not at.exception
    assert any("분석 서버에 연결하지 못했습니다" in e.value for e in at.error)
    assert not any("최대 1분" in i.value for i in at.info)  # 불러오는 중 안내는 지운다
    assert at.title[0].value == "Flip:primary[Fact]"


def test_a_bad_api_url_is_explained_without_echoing_it(monkeypatch: pytest.MonkeyPatch) -> None:
    def bad() -> RemoteRuntime:
        raise ValueError("FLIPFACT_API_URL 값 ftp://internal.example:9 는 쓸 수 없다.")

    monkeypatch.setattr("flipfact.ui.page.default_runtime", bad)

    at = AppTest.from_function(_no_runtime_script, default_timeout=30).run()

    assert not at.exception and any("FLIPFACT_API_URL" in e.value for e in at.error)
    assert "internal.example" not in " ".join(texts(at.error))  # 설정 값은 화면에 싣지 않는다


def _no_runtime_script():  # type: ignore[no-untyped-def]
    from flipfact.ui.page import run

    run()


def test_the_server_going_away_later_gives_messages_not_a_traceback(server: TestClient) -> None:
    http = FlakyHttp(server)
    at = start(remote_runtime(http))
    http.down = True

    at = analyze(at, SECRET_TEXT)

    assert not at.exception
    assert any("분석 서버에 연결하지 못했습니다" in e.value for e in at.error)
    assert any("남은 횟수를 불러오지 못했습니다" in c.value for c in at.caption)
    assert SECRET_TEXT not in live_body(at) + " ".join(texts(at.error))
    assert position(at, "Flip:primary[Fact]") >= 0  # 화면은 계속 그려진다
