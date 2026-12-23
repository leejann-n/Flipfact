"""통일된 에러 응답. 어떤 경우에도 `{"error": {"code", "message"}}` 한 가지 모양이다.

- 사용자 입력을 되돌려 보내지 않는다(검증 오류에 입력 값을 싣지 않는다).
- 예상하지 못한 오류는 500과 고정 문구만 낸다. 내부 정보와 요청 내용은 응답·로그에 남기지 않는다.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from flipfact.api.schemas import ErrorBody, ErrorResponse
from flipfact.service.limits import LimitExceededError
from flipfact.service.models import InvalidRequestError

logger = logging.getLogger("flipfact.api")

INVALID_STATUS = {
    "text_too_long": 413,
    "image_too_large": 413,
    "photo_unavailable": 503,
    "wardrobe_too_large": 413,
    "wardrobe_busy": 429,
}  # 나머지 InvalidRequestError 코드는 400
HTTP_CODES = {
    400: "bad_request",
    404: "not_found",
    405: "method_not_allowed",
    411: "length_required",
    413: "request_too_large",
    415: "unsupported_media_type",
}
INTERNAL_MESSAGE = "서버에서 문제가 생겼다. 잠시 뒤 다시 시도해 주세요."


class ApiError(Exception):
    """API 계층이 직접 내는 오류(요청 형식 문제)."""

    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.headers = status, code, message, headers or {}


def error_response(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message))
    return JSONResponse(body.model_dump(), status_code=status, headers=headers)


def error_event_data(code: str, message: str) -> str:
    """SSE `error` 이벤트의 data. 응답 본문과 같은 형식이다."""
    return ErrorResponse(error=ErrorBody(code=code, message=message)).model_dump_json()


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api(_: Request, error: ApiError) -> JSONResponse:
        return error_response(error.status, error.code, error.message, error.headers)

    @app.exception_handler(InvalidRequestError)
    async def _invalid(_: Request, error: InvalidRequestError) -> JSONResponse:
        return error_response(INVALID_STATUS.get(error.code, 400), error.code, error.message)

    @app.exception_handler(LimitExceededError)
    async def _limit(request: Request, error: LimitExceededError) -> JSONResponse:
        headers = {}
        if (
            "daily" in error.code
        ):  # 하루 한도는 다음 KST 자정에 풀린다. 세션 한도는 기다려도 안 풀린다
            headers["Retry-After"] = str(request.app.state.runtime.limiter.seconds_until_reset())
        return error_response(429, error.code, error.message, headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, __: RequestValidationError) -> JSONResponse:
        return error_response(422, "invalid_request", "요청 형식이 올바르지 않다.")

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, error: StarletteHTTPException) -> JSONResponse:
        code = HTTP_CODES.get(error.status_code, f"http_{error.status_code}")
        return error_response(error.status_code, code, "요청을 처리할 수 없다.")

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, error: Exception) -> JSONResponse:
        # 요청 내용이 담길 수 있어 예외 메시지와 본문은 남기지 않는다. 종류와 경로만 남긴다.
        logger.error("처리하지 못한 오류 %s (%s)", type(error).__name__, request.url.path)
        return error_response(500, "internal_error", INTERNAL_MESSAGE)
