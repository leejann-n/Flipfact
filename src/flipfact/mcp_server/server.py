# ruff: noqa: E501  (한국어 설명 줄 길이)
"""FlipFact MCP 서버 (stdio). `uv run python -m flipfact.mcp_server.server` (ADR-046).

- 도구의 판정은 `tools.FlipFactTools`(= 기존 함수)가 한다. 유료 LLM 호출이 없고 입력을 저장하지 않는다.
- 모델 로딩은 수십 초가 걸릴 수 있어, 서버가 뜨면 **뒤에서** 미리 불러온다(FLIPFACT_MCP_PRELOAD=off로 끈다). 연결(핸드셰이크)과
  도구 목록은 로딩을 기다리지 않고, 로딩 중에 온 도구 호출은 끝날 때까지 기다린다.
- 표준출력은 MCP 메시지 전용이다. 기록은 표준오류로 낸다.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceNotFoundError, ToolError

from flipfact import config
from flipfact.mcp_server.models import (
    CheckResponse,
    CompareResponse,
    KnowledgeResponse,
    NormalizeResponse,
    RecallResponse,
    RoutineResponse,
)
from flipfact.mcp_server.tools import FlipFactTools
from flipfact.observability.tracing import force_tracing_off
from flipfact.personalize.wardrobe import Product
from flipfact.service.ingredients import IngredientDetail
from flipfact.service.models import InvalidRequestError

logger = logging.getLogger("flipfact.mcp")
T = TypeVar("T")

INSTRUCTIONS = """\
FlipFact는 식품의약품안전처 자료로 화장품 성분표를 검사한다. 답할 때 지켜 주세요.
- 도구가 준 판정과 근거만 말하고, 주장마다 source_id나 출처를 함께 보여 주세요.
- 결과에 없는 것은 "확인하지 못했다"고 말하고 "안전하다"·"문제없다"고 하지 마세요.
- 사용자의 질문은 도구의 question(검색은 query)에 원문 그대로 넘겨 주세요.
- medical_notice가 있으면 그대로 보여 주고 의학적 판단을 덧붙이지 마세요.
- allergies의 status가 unrecognized나 uncertain이면 "없다"고 말하지 마세요.
- 회수 이력은 scope를 함께 알려 주고, 이력이 없다고 "회수되지 않았다"·"안전하다"고 하지 마세요.
- disclaimer를 함께 알려 주세요."""

NORMALIZE_DOC = """화장품 성분표의 이름을 식약처 성분 사전의 성분에 연결한다(규정 검사는 하지 않는다).
text: 성분표(쉼표나 줄바꿈으로 구분). question: 사용자의 질문 원문(있으면 그대로)."""

CHECK_DOC = """화장품 성분표를 식약처 금지·제한 성분 규정(별표 1·2)과 대조한다. 성분표 검사의 기본 도구다.
text: 전성분표 원문. question: 사용자의 질문 원문(있으면 그대로).
allergies: 사용자가 피하고 싶다고 말한 성분 이름. pregnant_or_nursing: 임신·수유 중이라고 말했으면 true."""

SEARCH_DOC = """성분 하나에 대한 공식 근거 문서를 찾는다. 문서가 없는 성분은 "공식 근거 없음"이다.
ingredient: 성분 이름 하나. query: 사용자의 질문 원문(있으면 그대로)."""

ROUTINE_DOC = """여러 제품을 함께 쓸 때의 식약처 주의사항 안내, 통념 확인, 반응 기록 분석을 한다.
products: 제품마다 id(서로 다른 값), name, product_type, slots(am/pm), ingredients(성분 이름 목록),
reaction(trouble/ok, 모르면 생략). 성분이나 제품 유형을 추측해서 채우지 말고 사용자에게 물어보세요.
allergies·pregnant_or_nursing: 사용자가 말한 것. question: 사용자의 질문 원문(있으면 그대로)."""


COMPARE_DOC = """화장품 두 개의 전성분표를 비교한다. 겹치는 성분, 한쪽에만 있는 성분, 각각 규정에 걸린 성분.
text_a, text_b: 전성분표 원문. 없으면 지어내지 말고 사용자에게 달라고 한다. question: 사용자의 질문 원문.
allergies·pregnant_or_nursing: 사용자가 말한 것. 어느 쪽이 낫다는 판정은 하지 않는다."""

RECALL_DOC = """제품 이름으로 식약처 화장품 회수·판매중지 이력의 후보를 찾는다(공개 기간 안의 이력만).
product_name: 제품 이름만(질문 문장이 아니다). question: 사용자의 질문 원문(있으면 그대로).
이력이 없다는 것은 안전하다는 뜻이 아니다."""


class _Lazy:
    """처음 필요할 때 한 번만 만든다. 만들다 실패하면 다음 호출에서 다시 시도한다."""

    def __init__(self, load: Callable[[], FlipFactTools]) -> None:
        self._load, self._lock = load, threading.Lock()
        self._tools: FlipFactTools | None = None

    def get(self) -> FlipFactTools:
        with self._lock:
            if self._tools is None:
                started = time.perf_counter()
                self._tools = self._load()
                logger.info("데이터·모델 준비 %.1f초", time.perf_counter() - started)
            return self._tools

    def preload(self) -> None:
        try:
            self.get()
        except Exception:  # 서버는 살려 두고, 도구 호출 때 다시 시도해 오류를 알린다
            logger.exception("미리 불러오기 실패")


def build_server(load: Callable[[], FlipFactTools], *, preload: bool = False) -> MCPServer:
    lazy = _Lazy(load)

    @asynccontextmanager
    async def lifespan(server: MCPServer) -> AsyncIterator[None]:
        # stdio 서버가 표준출력을 잡은 뒤라, 라이브러리 출력이 메시지에 섞이지 않는다
        if preload:
            threading.Thread(target=lazy.preload, daemon=True).start()
        yield

    server = MCPServer("flipfact", instructions=INSTRUCTIONS, lifespan=lifespan)

    def call(name: str, work: Callable[[FlipFactTools], T]) -> T:
        started, outcome = time.perf_counter(), "error"
        try:
            result = work(lazy.get())
            outcome = "ok"
            return result
        except InvalidRequestError as error:  # 메시지에는 입력 값이 없다
            raise ToolError(error.message) from None
        finally:  # 입력과 결과는 남기지 않는다. 시간에는 모델 준비를 기다린 시간이 포함된다
            logger.info(
                "도구 %s pid=%d %.2f초 %s",
                name,
                os.getpid(),
                time.perf_counter() - started,
                outcome,
            )

    @server.tool(description=NORMALIZE_DOC)
    def normalize_ingredients(text: str, question: str | None = None) -> NormalizeResponse:
        return call("normalize_ingredients", lambda t: t.normalize_ingredients(text, question))

    @server.tool(description=CHECK_DOC)
    def check_regulations(
        text: str,
        question: str | None = None,
        allergies: list[str] | None = None,
        pregnant_or_nursing: bool = False,
    ) -> CheckResponse:
        return call(
            "check_regulations",
            lambda t: t.check_regulations(text, question, allergies or [], pregnant_or_nursing),
        )

    @server.tool(description=SEARCH_DOC)
    def search_ingredient_knowledge(ingredient: str, query: str | None = None) -> KnowledgeResponse:
        return call(
            "search_ingredient_knowledge",
            lambda t: t.search_ingredient_knowledge(ingredient, query),
        )

    @server.tool(description=ROUTINE_DOC)
    def check_routine(
        products: list[Product],
        allergies: list[str] | None = None,
        pregnant_or_nursing: bool = False,
        question: str | None = None,
    ) -> RoutineResponse:
        return call(
            "check_routine",
            lambda t: t.check_routine(products, allergies or [], pregnant_or_nursing, question),
        )

    @server.tool(description=COMPARE_DOC)
    def compare_products(
        text_a: str,
        text_b: str,
        question: str | None = None,
        allergies: list[str] | None = None,
        pregnant_or_nursing: bool = False,
    ) -> CompareResponse:
        return call(
            "compare_products",
            lambda t: t.compare_products(
                text_a, text_b, question, allergies or [], pregnant_or_nursing
            ),
        )

    @server.tool(description=RECALL_DOC)
    def check_recall(product_name: str, question: str | None = None) -> RecallResponse:
        return call("check_recall", lambda t: t.check_recall(product_name, question))

    @server.resource("ingredient://{ingredient_id}", mime_type="application/json")
    def ingredient(ingredient_id: str) -> IngredientDetail:
        """성분 상세: 사전의 이름·CAS·별칭과 해당하는 규정(source_id 포함)."""
        detail = lazy.get().ingredient(ingredient_id)
        if detail is None:
            raise ResourceNotFoundError("그 성분을 찾을 수 없습니다.")
        return detail

    return server


def load_tools() -> FlipFactTools:
    """실제 데이터와 임베딩 모델을 불러온다. LLM·비전 클라이언트는 만들지 않는다."""
    from flipfact.agent.factory import build_agent_deps
    from flipfact.deploy.startup import prepare_data
    from flipfact.service.ingredients import SqliteIngredientReader
    from flipfact.service.recall import load_recall_lookup
    from flipfact.service.wardrobe import build_wardrobe_service

    prepare_data()  # 데이터가 번들 기록과 어긋나면 시작하지 않는다 (ADR-035)
    deps = build_agent_deps(None, None)
    return FlipFactTools(
        deps,
        SqliteIngredientReader(config.DB_PATH, deps.checker),
        build_wardrobe_service(deps.normalizer, deps.same_ingredient),
        recalls=load_recall_lookup(config.RECALL_DB_PATH),
    )


def main() -> None:
    force_tracing_off()  # 사용자 입력을 밖으로 보내지 않는다 (ADR-054)
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # Windows 로그의 한글
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(name)s %(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)  # 모델 확인 요청 로그를 줄인다
    preload = config.get_settings().mcp_preload
    build_server(load_tools, preload=preload).run("stdio")


if __name__ == "__main__":
    main()
