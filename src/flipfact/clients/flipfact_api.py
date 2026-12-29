"""FlipFact API를 HTTP로 부르는 클라이언트. UI의 HTTP 모드(`FLIPFACT_API_URL`)가 쓴다.

- 외부 호출이므로 `clients/`에 둔다. 테스트는 가짜 전송(MockTransport)이나 TestClient를 넣는다.
- 서버의 입력 오류(400·413·422·503 photo_unavailable)와 한도 거부(429)는 직접 모드와 **같은 예외**
  (`InvalidRequestError`, `LimitExceededError`)로 돌려준다. 그래서 화면은 두 모드를 구별하지 않는다.
- 연결 실패·서버 오류·알아볼 수 없는 응답은 `ApiUnavailableError` 하나로 모은다. 이 예외의 문구에는
  주소·입력 내용·서버의 내부 정보를 싣지 않는다(원인 예외도 잇지 않는다).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator

import httpx
from pydantic import ValidationError

from flipfact import config
from flipfact.api.schemas import AnalyzeResponse, ErrorResponse, HealthResponse, UsageOut
from flipfact.personalize.wardrobe import Wardrobe, export_wardrobe
from flipfact.service.ask import AskResult
from flipfact.service.compare import CompareResult
from flipfact.service.limits import LimitExceededError
from flipfact.service.models import (
    AnalysisRequest,
    InvalidRequestError,
    Profile,
    ProgressEvent,
    ResultEvent,
)
from flipfact.service.recall import RecallView
from flipfact.service.wardrobe import WardrobeReport

SESSION_HEADER = "X-Session-Id"
UNAVAILABLE_MESSAGE = "분석 서버에 연결하지 못했거나 응답을 읽지 못했다."
_URL = re.compile(config.API_CLIENT_URL_PATTERN)


class ApiUnavailableError(Exception):
    """서버에 닿지 못했거나 서버가 실패했다. 사용자 입력 탓이 아니다."""

    def __init__(self, code: str = "api_unavailable") -> None:
        super().__init__(UNAVAILABLE_MESSAGE)
        self.code = code


class FlipFactApiClient:
    def __init__(self, base_url: str, *, http: httpx.Client | None = None) -> None:
        if not _URL.fullmatch(base_url.strip()):
            raise ValueError("FLIPFACT_API_URL은 http:// 또는 https:// 로 시작하는 주소여야 한다.")
        self._base = base_url.strip().rstrip("/")
        self._http = http or httpx.Client(
            timeout=httpx.Timeout(
                config.API_CLIENT_READ_TIMEOUT_S, connect=config.API_CLIENT_CONNECT_TIMEOUT_S
            ),
            follow_redirects=False,
        )
        self.last_usage: UsageOut | None = None  # 가장 최근 분석 결과에 실린 남은 횟수

    # ---- 조회 ----

    def health(self) -> HealthResponse:
        response = self._send("GET", "/health")
        return self._parse(HealthResponse, response)

    def usage(self, session_id: str | None) -> UsageOut:
        response = self._send("GET", "/usage", headers=_session_header(session_id))
        usage = self._parse(UsageOut, response)
        self.last_usage = usage
        return usage

    # ---- 화장대 ----

    def check_wardrobe(self, wardrobe: Wardrobe) -> WardrobeReport:
        response = self._send(
            "POST",
            "/wardrobe/check",
            content=export_wardrobe(wardrobe).encode(),
            headers={"content-type": "application/json"},
        )
        return self._parse(WardrobeReport, response)

    # ---- 물어보기 · 비교 · 회수 ----

    def ask(
        self, question: str, label_text: str | None, focus: list[str], session_id: str | None
    ) -> AskResult:
        response = self._send(
            "POST",
            "/ask",
            headers=_session_header(session_id),
            json={"question": question, "label_text": label_text, "focus": focus},
        )
        return self._parse(AskResult, response)

    def compare(self, text_a: str, text_b: str, profile: Profile) -> CompareResult:
        body = {"text_a": text_a, "text_b": text_b, "profile": profile.model_dump()}
        return self._parse(CompareResult, self._send("POST", "/compare", json=body))

    def recalls(self, product_name: str) -> RecallView:
        response = self._send("GET", "/recalls", params={"name": product_name})
        return self._parse(RecallView, response)

    # ---- 분석 ----

    def stream(
        self, request: AnalysisRequest, session_id: str | None
    ) -> Iterator[ProgressEvent | ResultEvent]:
        """요청을 보내고 상태를 확인한 뒤 이벤트 반복자를 돌려준다.

        입력·한도 오류는 직접 모드처럼 **반복자를 받기 전에** 예외로 나온다.
        """
        response = self._send(
            "POST",
            "/analyze/stream",
            headers=_session_header(session_id),
            stream=True,
            **_body(request),
        )
        try:
            if response.status_code != 200:
                response.read()
                raise _error_for(response)
        except BaseException:
            response.close()
            raise
        return self._events(response)

    def _events(self, response: httpx.Response) -> Iterator[ProgressEvent | ResultEvent]:
        got_result = False
        try:
            for name, data in _sse_blocks(response):
                if name == "progress":
                    yield _validate(ProgressEvent, data)
                elif name == "result":
                    body = _validate(AnalyzeResponse, data)
                    self.last_usage = body.usage
                    got_result = True
                    yield ResultEvent(report=body.report, degraded_reason=body.degraded_reason)
                elif name == "error":
                    raise ApiUnavailableError(_error_code(data))
        except httpx.HTTPError:
            raise ApiUnavailableError("stream_broken") from None
        finally:
            response.close()
        if not got_result:
            raise ApiUnavailableError("no_result")

    # ---- 내부 ----

    def _send(self, method: str, path: str, *, stream: bool = False, **kwargs) -> httpx.Response:  # type: ignore[no-untyped-def]
        try:
            request = self._http.build_request(method, self._base + path, **kwargs)
            return self._http.send(request, stream=stream)
        except httpx.HTTPError:
            raise ApiUnavailableError("connection_failed") from None  # 주소·입력을 싣지 않는다

    def _parse(self, model, response: httpx.Response):  # type: ignore[no-untyped-def]
        if response.status_code != 200:
            raise _error_for(response)
        try:
            return model.model_validate_json(response.content)
        except ValidationError:
            raise ApiUnavailableError("bad_response") from None


def _session_header(session_id: str | None) -> dict[str, str]:
    return {SESSION_HEADER: session_id} if session_id else {}


def _body(request: AnalysisRequest) -> dict:
    """텍스트는 JSON, 사진은 멀티파트(서버가 받는 두 형식)."""
    profile = request.profile
    if request.image_bytes is None:
        return {
            "json": {
                "text": request.text,
                "question": request.question,
                "profile": profile.model_dump(),
                "mode": request.mode,
            }
        }
    fields: dict[str, str | list[str]] = {
        "pregnant_or_nursing": "true" if profile.pregnant_or_nursing else "false",
        "allergies": list(profile.allergies),
        "mode": request.mode,
    }
    if request.text:
        fields["text"] = request.text
    if request.question:
        fields["question"] = request.question
    return {
        "data": fields,
        "files": {"image": ("photo", request.image_bytes, "application/octet-stream")},
    }


def _error_for(response: httpx.Response) -> Exception:
    code, message = _error_fields(response)
    if code is None:
        return ApiUnavailableError(f"http_{response.status_code}")
    message = message[: config.API_CLIENT_MAX_ERROR_CHARS]
    if response.status_code == 429:
        return LimitExceededError(code, message)
    if 400 <= response.status_code < 500 or code == "photo_unavailable":
        return InvalidRequestError(code, message)
    return ApiUnavailableError(code)


def _error_fields(response: httpx.Response) -> tuple[str | None, str]:
    try:
        body = ErrorResponse.model_validate_json(response.content)
    except ValidationError:
        return None, ""
    return body.error.code, body.error.message


def _error_code(data: str) -> str:
    try:
        return ErrorResponse.model_validate_json(data).error.code
    except ValidationError:
        return "bad_error_event"


def _validate(model, data: str):  # type: ignore[no-untyped-def]
    try:
        return model.model_validate_json(data)
    except (ValidationError, json.JSONDecodeError):
        raise ApiUnavailableError("bad_event") from None


def _sse_blocks(response: httpx.Response) -> Iterator[tuple[str, str]]:
    """SSE를 (이벤트 이름, data) 쌍으로 읽는다. 빈 줄이 한 이벤트의 끝이다."""
    name, data = "message", []
    for line in response.iter_lines():
        if line == "":
            if data:
                yield name, "\n".join(data)
            name, data = "message", []
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
    if data:  # 마지막 빈 줄 없이 끝난 경우
        yield name, "\n".join(data)
