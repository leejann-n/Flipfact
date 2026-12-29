"""요청마다 서비스를 조립한다. 실제 클라이언트는 `builder`로 받아서 **요청마다 새로** 만든다.

이유: LLM·비전 클라이언트는 마지막 호출의 사용량(`last_usage`)을 인스턴스에 저장한다. 동시 요청이
클라이언트를 같이 쓰면 사용량이 섞여 비용이 틀어진다. 무거운 부분(정규화 모델, 규칙, 색인)은
`base_deps`로 한 번만 만들어 공유한다(읽기만 한다).

웹 서비스는 사용자 입력을 남기는 로그를 쓰지 않으므로 로그 경로는 항상 끈다(ADR-036).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from flipfact.agent.factory import photo_ocr_engine
from flipfact.agent.graph import AgentDeps
from flipfact.clients.llm import LLMClient
from flipfact.clients.vision_llm import MeteredVision, VisionClient
from flipfact.observability.cost import BudgetGuard, CostMeter, MeteredLLM
from flipfact.service.analysis import AnalysisService
from flipfact.service.guarded import ServiceFactory


def make_plain_service(base_deps: AgentDeps) -> AnalysisService:
    """LLM·사진·로그가 없는 분석 서비스. 비교와 "물어보기"가 판정과 근거를 읽는 데 쓴다."""
    return AnalysisService(
        replace(
            base_deps,
            llm=None,
            judge_llm=None,
            ocr=None,
            guard_log_path=None,
            verify_log_path=None,
        )
    )


def make_service_factory(
    base_deps: AgentDeps,
    *,
    llm_builder: Callable[[], LLMClient] | None = None,
    judge_builder: Callable[[], LLMClient] | None = None,
    vision_builder: Callable[[], VisionClient] | None = None,
) -> ServiceFactory:
    """빌더가 없으면 그 기능은 꺼진다(LLM 없음: 결정적 리포트만, 비전 없음: 사진 입력 불가)."""

    def factory(meter: CostMeter, guard: BudgetGuard) -> AnalysisService:
        llm = MeteredLLM(llm_builder(), meter, guard, "draft_report") if llm_builder else None
        judge = MeteredLLM(judge_builder(), meter, guard, "verify") if judge_builder else None
        ocr = None
        if vision_builder:
            ocr = photo_ocr_engine(MeteredVision(vision_builder(), meter, guard, node="ocr"))
        deps = replace(
            base_deps,
            llm=llm,
            judge_llm=judge,
            ocr=ocr,
            guard_log_path=None,
            verify_log_path=None,
        )
        return AnalysisService(deps)

    return factory
