"""FastAPI 앱. `uv run uvicorn flipfact.api.main:app`.

- POST /analyze          성분표(JSON 텍스트 또는 멀티파트 사진) → 리포트
- POST /analyze/stream   같은 입력, 노드별 진행 상황을 SSE로 보내고 마지막에 결과
- GET  /ingredients/{id} 성분 마스터와 해당 규정(근거 source_id 포함)
- GET  /health           상태와 데이터 기준일
- GET  /usage            남은 횟수(세션 헤더가 있으면 세션 몫도). 횟수를 쓰지 않는다
- POST /wardrobe/check   화장대 JSON → 루틴 안내·통념 체크·반응 기록. 저장하지 않는다
- POST /ask              자유 질문 → 라우터 (ADR-051). 저장하지 않는다
- POST /compare          성분표 두 개 비교 (LLM 없음)
- GET  /recalls          회수·판매중지 이력의 이름 후보 (name 쿼리)

세션은 `X-Session-Id` 헤더로 구분한다(없으면 세션 한도 없이 하루 한도만).
서버가 세션을 발급하지 않는다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Protocol

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from flipfact import config
from flipfact.api.errors import ApiError, error_event_data, logger, register_error_handlers
from flipfact.api.requests import (
    read_analysis_request,
    read_json_body,
    read_wardrobe,
    session_id_from,
)
from flipfact.api.schemas import (
    AnalyzeResponse,
    AskBody,
    CompareBody,
    HealthResponse,
    UsageOut,
)
from flipfact.service.ask import AskResult, AskService
from flipfact.service.compare import CompareResult, CompareService
from flipfact.service.guarded import GuardedAnalysis
from flipfact.service.ingredients import DataInfo, IngredientDetail
from flipfact.service.limits import UsageLimiter
from flipfact.service.models import ProgressEvent, ResultEvent
from flipfact.service.recall import RecallLookup, RecallView
from flipfact.service.wardrobe import WardrobeReport, WardrobeService


class IngredientReader(Protocol):
    def get(self, ingredient_id: str) -> IngredientDetail | None: ...


@dataclass
class Runtime:
    """앱이 쓰는 부품 묶음. 테스트는 가짜를, 실행은 `runtime.build_runtime()`의 진짜를 넣는다."""

    analysis: GuardedAnalysis
    limiter: UsageLimiter
    ingredients: IngredientReader
    data_info: DataInfo | None
    llm_enabled: bool
    photo_enabled: bool
    wardrobe: WardrobeService | None = None
    ask: AskService | None = None
    compare: CompareService | None = None
    recalls: RecallLookup | None = None


def create_app(runtime: Runtime | None = None) -> FastAPI:
    """`runtime`이 없으면 서버가 시작할 때 환경 설정으로 만든다(import 때 모델을 로딩하지 않게)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if getattr(app.state, "runtime", None) is None:
            from flipfact.api.runtime import build_runtime

            app.state.runtime = await run_in_threadpool(build_runtime)
        yield

    app = FastAPI(title="FlipFact API", lifespan=lifespan)
    app.state.runtime = runtime
    register_error_handlers(app)

    def rt(request: Request) -> Runtime:
        return request.app.state.runtime

    @app.get("/health", response_model=HealthResponse)
    async def health(request: Request) -> HealthResponse:
        runtime = rt(request)
        return HealthResponse(
            ask_enabled=runtime.ask is not None,
            compare_enabled=runtime.compare is not None,
            recall_enabled=runtime.recalls is not None,
            wardrobe_enabled=runtime.wardrobe is not None,
            llm_enabled=runtime.llm_enabled,
            photo_enabled=runtime.photo_enabled,
            data=runtime.data_info,
        )

    @app.get("/usage", response_model=UsageOut)
    async def usage(request: Request) -> UsageOut:
        """화면이 분석 전에도 남은 횟수를 그릴 수 있게 한다. 조회는 횟수를 쓰지 않는다."""
        return UsageOut.from_usage(rt(request).limiter.usage(session_id_from(request)))

    @app.post("/analyze", response_model=AnalyzeResponse)
    async def analyze(request: Request) -> AnalyzeResponse:
        runtime, session = rt(request), session_id_from(request)
        analysis_request = await read_analysis_request(request)
        result = await run_in_threadpool(runtime.analysis.run, analysis_request, session)
        return _response(runtime, result, session)

    @app.post("/analyze/stream")
    async def analyze_stream(request: Request) -> StreamingResponse:
        runtime, session = rt(request), session_id_from(request)
        analysis_request = await read_analysis_request(request)
        # 입력 오류와 사진 한도 거부는 여기서 예외로 나가 일반 에러 응답이 된다(스트림 시작 전).
        stream = await run_in_threadpool(runtime.analysis.stream, analysis_request, session)
        return StreamingResponse(
            _sse(runtime, stream, session),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/wardrobe/check", response_model=WardrobeReport)
    async def wardrobe_check(request: Request) -> WardrobeReport:
        service = rt(request).wardrobe
        if service is None:
            raise ApiError(503, "wardrobe_unavailable", "이 서버에서는 화장대를 쓸 수 없습니다.")
        return await run_in_threadpool(service.check, await read_wardrobe(request))

    @app.post("/ask", response_model=AskResult)
    async def ask(request: Request) -> AskResult:
        service = _require(rt(request).ask, "ask_unavailable")
        session = session_id_from(request)
        body = await read_json_body(request, AskBody)
        return await run_in_threadpool(
            service.ask,
            body.question,
            label_text=body.label_text,
            focus=body.focus,
            session_id=session,
        )

    @app.post("/compare", response_model=CompareResult)
    async def compare(request: Request) -> CompareResult:
        service = _require(rt(request).compare, "compare_unavailable")
        body = await read_json_body(request, CompareBody)
        return await run_in_threadpool(service.compare, body.text_a, body.text_b, body.profile)

    @app.get("/recalls", response_model=RecallView)
    async def recalls(request: Request, name: str = "") -> RecallView:
        lookup = _require(rt(request).recalls, "recalls_unavailable")
        if len(name) > config.RECALL_MAX_QUERY_CHARS:
            raise ApiError(422, "invalid_request", "제품 이름이 너무 길다.")
        return await run_in_threadpool(lookup.lookup, name)

    @app.get("/ingredients/{ingredient_id}")
    async def ingredient(ingredient_id: str, request: Request) -> IngredientDetail:
        detail = await run_in_threadpool(rt(request).ingredients.get, ingredient_id)
        if detail is None:
            raise ApiError(404, "ingredient_not_found", "그 성분을 찾을 수 없다.")
        return detail

    return app


def _require(part, code: str):  # type: ignore[no-untyped-def]
    if part is None:
        raise ApiError(503, code, "이 서버에서는 이 기능을 쓸 수 없습니다.")
    return part


def _response(runtime: Runtime, result: ResultEvent, session: str | None) -> AnalyzeResponse:
    return AnalyzeResponse(
        report=result.report,
        degraded_reason=result.degraded_reason,
        usage=UsageOut.from_usage(runtime.limiter.usage(session)),
    )


def _event(name: str, data: str) -> str:
    return f"event: {name}\ndata: {data}\n\n"


def _sse(
    runtime: Runtime, stream: Iterator[ProgressEvent | ResultEvent], session: str | None
) -> Iterator[str]:
    """진행 이벤트는 바로 보내고, 결과는 스트림을 끝까지 소비해 비용 정산이 끝난 뒤에 보낸다."""
    result: ResultEvent | None = None
    try:
        for event in stream:
            if isinstance(event, ResultEvent):
                result = event
            else:
                yield _event("progress", event.model_dump_json())
    except Exception as error:  # 스트림 도중의 실패는 상태 코드를 바꿀 수 없어 이벤트로 알린다
        logger.error("스트림 처리 중 오류 %s", type(error).__name__)
        yield _event("error", error_event_data("internal_error", "분석 중 문제가 생겼다."))
        return
    finally:
        close = getattr(stream, "close", None)
        if close:
            close()  # 화면이 닫혀도 비용을 정산한다
    if result is not None:
        yield _event("result", _response(runtime, result, session).model_dump_json())


app = create_app()
