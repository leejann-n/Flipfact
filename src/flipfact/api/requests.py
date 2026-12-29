"""요청 읽기: 세션 헤더, 크기 제한, JSON(텍스트)과 멀티파트(사진) 해석.

사진은 **메모리에서만** 다룬다(ADR-036). Starlette는 멀티파트의 파일이 1MB를 넘으면 디스크 임시
파일로 넘기므로, 그 경계를 사진 상한 이상으로 올린다.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ValidationError
from starlette.formparsers import MultiPartParser
from starlette.requests import Request

from flipfact import config
from flipfact.api.errors import ApiError
from flipfact.api.schemas import TextAnalyzeBody
from flipfact.personalize.wardrobe import Wardrobe, WardrobeError, import_wardrobe
from flipfact.service.models import AnalysisRequest, Profile

# 업로드 파일이 이 크기 이하면 메모리에 둔다(요청 전체 상한이 이미 이 값 안이다).
MultiPartParser.spool_max_size = config.SERVICE_MAX_REQUEST_BYTES

SESSION_HEADER = "X-Session-Id"
_SESSION = re.compile(config.SERVICE_SESSION_ID_PATTERN)
_TRUE = {"true", "1", "on", "yes"}


def session_id_from(request: Request) -> str | None:
    """헤더가 없으면 None: 세션 한도 없이 하루 전체 한도만 적용된다(ADR-036)."""
    value = request.headers.get(SESSION_HEADER)
    if not value:
        return None
    if not _SESSION.fullmatch(value):
        raise ApiError(400, "bad_session_id", f"{SESSION_HEADER}는 영문·숫자·-·_ 8~64자여야 한다.")
    return value


def _check_length(request: Request, content_type: str) -> None:
    length = request.headers.get("content-length")
    if length is None or not length.isdigit():
        raise ApiError(411, "length_required", "Content-Length가 필요하다.")
    limit = (
        config.SERVICE_MAX_JSON_BYTES
        if content_type == "application/json"
        else config.SERVICE_MAX_REQUEST_BYTES
    )
    if int(length) > limit:
        raise ApiError(413, "request_too_large", "요청이 너무 크다.")


async def read_wardrobe(request: Request) -> Wardrobe:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/json":
        raise ApiError(415, "unsupported_media_type", "application/json으로 보내 주세요.")
    length = request.headers.get("content-length")
    if length is None or not length.isdigit():
        raise ApiError(411, "length_required", "Content-Length가 필요하다.")
    if int(length) > config.WARDROBE_MAX_FILE_BYTES:
        raise ApiError(413, "request_too_large", "요청이 너무 크다.")
    try:
        return import_wardrobe(await request.body())
    except WardrobeError as error:  # 메시지에는 파일 내용이 없다
        raise ApiError(422, "invalid_wardrobe", str(error)) from None


async def read_json_body(request: Request, schema: type[BaseModel]):  # type: ignore[no-untyped-def]
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/json":
        raise ApiError(415, "unsupported_media_type", "application/json으로 보내 주세요.")
    _check_length(request, content_type)
    try:
        return schema.model_validate_json(await request.body())
    except ValidationError:  # 입력 값을 되돌려 보내지 않으려고 오류 내용은 버린다
        raise ApiError(422, "invalid_request", "요청 형식이 올바르지 않다.") from None


async def read_analysis_request(request: Request) -> AnalysisRequest:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in ("application/json", "multipart/form-data"):
        raise ApiError(
            415,
            "unsupported_media_type",
            "application/json 또는 multipart/form-data로 보내 주세요.",
        )
    _check_length(request, content_type)
    if content_type == "application/json":
        return await _from_json(request)
    return await _from_form(request)


async def _from_json(request: Request) -> AnalysisRequest:
    try:
        body = TextAnalyzeBody.model_validate_json(await request.body())
    except ValidationError:  # 입력 값을 되돌려 보내지 않으려고 오류 내용은 버린다
        raise ApiError(422, "invalid_request", "요청 형식이 올바르지 않다.") from None
    return AnalysisRequest(**body.model_dump())


async def _from_form(request: Request) -> AnalysisRequest:
    form = await request.form(max_files=1, max_fields=20)
    try:
        image = form.get("image")
        image_bytes = None
        if image is not None:
            if isinstance(image, str):
                raise ApiError(422, "invalid_request", "image는 파일이어야 한다.")
            image_bytes = await image.read() or None  # 비어 있는 파일 칸은 없는 것으로 본다
        text, question, mode = (form.get(k) for k in ("text", "question", "mode"))
        allergies = form.getlist("allergies")
        if any(not isinstance(v, str) for v in (text, question, mode, *allergies) if v is not None):
            raise ApiError(422, "invalid_request", "요청 형식이 올바르지 않다.")
        flag = str(form.get("pregnant_or_nursing") or "").lower() in _TRUE
        try:
            return AnalysisRequest(
                text=text or None,  # type: ignore[arg-type]
                image_bytes=image_bytes,
                question=question or None,  # type: ignore[arg-type]
                profile=Profile(pregnant_or_nursing=flag, allergies=list(allergies)),  # type: ignore[arg-type]
                mode=mode or "full",  # type: ignore[arg-type]
            )
        except ValidationError:
            raise ApiError(422, "invalid_request", "요청 형식이 올바르지 않다.") from None
    finally:
        await form.close()
