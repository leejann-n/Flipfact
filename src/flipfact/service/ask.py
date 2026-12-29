""" "물어보기": 자유 질문을 채택한 라우터(supervisor, ADR-002)로 나눠 답한다 (ADR-051).

- 모든 답에 의료 안내를 붙인다. 가드에 걸리면 가드의 고정 안내, 아니면 일반 안내다. 가드가 의료
  질문을 절반쯤 놓치기 때문이다(ADR-050).
- LLM 호출은 하루 비용 상한과 원장에 들어간다. 키가 없거나 한도에 닿거나 호출이 실패하면 규칙
  라우터로 내려가고 정확도가 낮다고 알린다.
- 질문과 대화 상태는 저장하지 않는다. 직전 성분표와 성분 표기는 호출하는 쪽이 들고 온다.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime

from pydantic import BaseModel

from flipfact.clients.llm import LLMClient
from flipfact.observability.cost import BudgetGuard, CostMeter, MeteredLLM
from flipfact.observability.ledger import LedgerEntry, RequestLedger
from flipfact.observability.timing import Clock, RequestTimer, known_nodes
from flipfact.router.models import Route, RouteContext
from flipfact.router.respond import Assistant, Reply
from flipfact.router.rules import route_by_rules
from flipfact.router.supervisor import build_supervisor
from flipfact.service.analysis import AnalysisService
from flipfact.service.limits import KST, Admission, UsageLimiter
from flipfact.service.models import AnalysisRequest
from flipfact.service.qa import DialogState
from flipfact.service.recall import RecallLookup

logger = logging.getLogger(__name__)

ASK_MEDICAL_NOTICE = (
    "이 답은 의학적 조언이 아닙니다. 피부 질환, 임신·수유, 복용 중인 약과 관련된 판단은 "
    "의사·약사와 상의하세요."
)
FALLBACK_NOTICE = (
    "지금은 AI를 쓰지 않고 낱말 규칙으로 질문을 나눴습니다. 정확도가 낮아 질문과 다른 답이 "
    "나올 수 있습니다."
)


class AskResult(BaseModel):
    reply: Reply
    focus: list[str]  # 다음 후속 질문에 그대로 넘긴다
    fallback_reason: str | None = None  # no_key / 한도 코드 / router_failed
    fallback_notice: str | None = None


class AskService:
    def __init__(
        self,
        service: AnalysisService,
        recalls: RecallLookup,
        limiter: UsageLimiter,
        *,
        llm_builder: Callable[[], LLMClient] | None = None,
        ledger: RequestLedger | None = None,
        clock: Clock = time.perf_counter,
    ) -> None:
        self._service = service
        self._assistant = Assistant(
            service, recalls.records, snapshot=recalls.snapshot, today=recalls.today
        )
        self._limiter = limiter
        self._builder = llm_builder
        self._ledger = ledger
        self._clock = clock

    @property
    def llm_enabled(self) -> bool:
        return self._builder is not None

    def ask(
        self,
        question: str,
        *,
        label_text: str | None = None,
        focus: Sequence[str] = (),
        session_id: str | None,
    ) -> AskResult:
        question = self._service.check_text(question)  # 잘못된 입력은 횟수를 쓰기 전에 거부한다
        timer = RequestTimer(self._clock)
        state = DialogState(focus=list(focus))
        if label_text:
            request = AnalysisRequest(text=label_text, mode="deterministic")
            with timer.measure():  # 직전 성분표를 다시 분석한 시간은 전체 시간에만 든다
                state.analysis = self._service.analyze(request).analysis
        admission = (
            self._limiter.admit_ask(session_id)
            if self._builder
            else Admission("ask", session_id, datetime.now(KST).date(), "deterministic", 0.0)
        )
        meter = CostMeter(uuid.uuid4().hex[:12])
        guard = BudgetGuard(admission.budget_usd)
        fallback = [admission.degraded_reason if self._builder else "no_key"]

        def router(text: str, context: RouteContext) -> Route:
            if fallback[0] is None:
                try:
                    llm = MeteredLLM(self._builder(), meter, guard, "supervisor")
                    return build_supervisor(llm)(text, context)
                except Exception as error:  # 어떤 실패든 규칙으로 답한다. 입력은 로그에 싣지 않는다
                    logger.warning("LLM 라우터 실패: %s", type(error).__name__)
                    fallback[0] = "router_failed"
            return route_by_rules(text, context)

        outcome = "error"

        def timed_router(text: str, context: RouteContext) -> Route:
            if fallback[0] is not None:  # 규칙 라우터는 모델 호출이 없어 따로 재지 않는다
                return router(text, context)
            with timer.measure() as span:
                span.node = "supervisor"
                return router(text, context)

        try:
            reply = self._assistant.respond(timed_router, question, state)
            outcome = "ok"
        finally:
            day_spent = self._limiter.settle(admission, meter.total_usd)
            self._record(admission, meter, guard, outcome, day_spent, fallback[0], timer)
        notice = reply.medical_notice or ASK_MEDICAL_NOTICE
        return AskResult(
            reply=reply.model_copy(update={"medical_notice": notice}),
            focus=state.focus,
            fallback_reason=fallback[0],
            fallback_notice=FALLBACK_NOTICE if fallback[0] else None,
        )

    def _record(self, admission, meter, guard, outcome, day_spent, reason, timer) -> None:  # type: ignore[no-untyped-def]
        if self._ledger is None:
            return
        tokens_in, tokens_out = meter.total_tokens
        self._ledger.record(
            LedgerEntry(
                time=datetime.now(KST).isoformat(timespec="seconds"),
                request_id=meter.run_id,
                kind="ask",
                granted_mode=admission.mode,
                degraded_reason=reason,
                outcome=outcome,
                calls=dict(Counter(r.node for r in meter.records)),
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                cost_usd=meter.total_usd,
                budget_usd=admission.budget_usd,
                budget_blocked_calls=guard.blocked_calls,
                day_spent_usd=day_spent,
                total_ms=timer.total_ms,
                node_ms=timer.node_ms,
                node_cost_usd=known_nodes(meter.cost_by_node),
            )
        )
