"""한도 + 분석 서비스 + 비용 기록을 한 번에 묶는다. API와 UI가 이 클래스를 부른다.

요청마다 새 `CostMeter`와 `BudgetGuard`(상한 = 허가가 준 요청 예산)를 만들어 서비스 조립 함수에
넘긴다. 끝나면 실제로 쓴 (추정) 비용을 한도 계산기에 돌려준다. 스트림을 중간에 닫아도 돌려준다.
`ledger`가 있으면 요청마다 요청 id·비용·호출 수만 기록한다(입력 내용은 남기지 않는다).
"""

from __future__ import annotations

import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Protocol

from flipfact.agent.models import AnalysisReport
from flipfact.observability.cost import BudgetGuard, CostMeter
from flipfact.observability.ledger import LedgerEntry, Outcome, RequestLedger
from flipfact.observability.timing import Clock, RequestTimer, known_nodes
from flipfact.service.limits import DEGRADE_MESSAGES, KST, Admission, UsageLimiter
from flipfact.service.models import (
    AnalysisRequest,
    InvalidRequestError,
    ProgressEvent,
    ResultEvent,
)


class Streamer(Protocol):
    def stream(self, request: AnalysisRequest) -> Iterator[ProgressEvent | ResultEvent]: ...


ServiceFactory = Callable[[CostMeter, BudgetGuard], Streamer]


class GuardedAnalysis:
    def __init__(
        self,
        limiter: UsageLimiter,
        service_factory: ServiceFactory,
        ledger: RequestLedger | None = None,
        clock: Clock = time.perf_counter,
    ) -> None:
        self._limiter = limiter
        self._factory = service_factory
        self._ledger = ledger
        self._clock = clock

    def analyze(self, request: AnalysisRequest, session_id: str | None) -> AnalysisReport:
        return self.run(request, session_id).report

    def run(self, request: AnalysisRequest, session_id: str | None) -> ResultEvent:
        """스트림을 끝까지 소비하고 결과 이벤트를 돌려준다. 돌려줄 때는 비용 정산이 끝나 있다."""
        result = None
        for event in self.stream(request, session_id):
            if isinstance(event, ResultEvent):
                result = event
        assert result is not None
        return result

    def stream(
        self, request: AnalysisRequest, session_id: str | None
    ) -> Iterator[ProgressEvent | ResultEvent]:
        """허가를 받고(사진이 막히면 `LimitExceededError`), 입력 오류는 시작 시점에 낸다."""
        kind = "photo" if request.image_bytes is not None else "text"
        admission = self._limiter.admit(kind, session_id, request.mode)
        meter = CostMeter(uuid.uuid4().hex[:12])
        guard = BudgetGuard(admission.budget_usd)
        timer = RequestTimer(self._clock)
        try:
            with timer.measure():  # 조립과 입력 검증(사진 디코딩 포함)은 전체 시간에만 든다
                service = self._factory(meter, guard)
                inner = service.stream(request.model_copy(update={"mode": admission.mode}))
        except InvalidRequestError:
            self._limiter.release(admission)  # 일을 하기 전에 실패했으니 건수를 돌려준다
            raise
        return self._run(inner, admission, meter, guard, timer)

    def _run(self, inner, admission, meter, guard, timer):  # type: ignore[no-untyped-def]
        outcome: Outcome = "error"  # 예외로 빠져나가면 이 값이 남는다
        got_result = False
        result_reason = admission.degraded_reason
        try:
            events = iter(inner)
            while True:
                with timer.measure() as span:
                    event = next(events, None)
                    if isinstance(event, ProgressEvent):
                        span.node = event.node
                if event is None:
                    break
                if isinstance(event, ResultEvent):
                    got_result = True
                    reason = admission.degraded_reason or event.degraded_reason
                    if reason:
                        event = _with_degrade_notice(event, reason)
                    result_reason = reason
                yield event
            outcome = "ok"
        except GeneratorExit:  # 받는 쪽이 스트림을 닫았다. 결과를 이미 냈다면 정상이다
            outcome = "ok" if got_result else "aborted"
            raise
        finally:
            day_spent = self._limiter.settle(admission, meter.total_usd)
            self._record(admission, meter, guard, outcome, day_spent, result_reason, timer)

    def _record(
        self,
        admission: Admission,
        meter: CostMeter,
        guard: BudgetGuard,
        outcome: Outcome,
        day_spent: float,
        degraded_reason: str | None,
        timer: RequestTimer,
    ) -> None:
        if self._ledger is None:
            return
        tokens_in, tokens_out = meter.total_tokens
        self._ledger.record(
            LedgerEntry(
                time=datetime.now(KST).isoformat(timespec="seconds"),
                request_id=meter.run_id,
                kind=admission.kind,
                granted_mode=admission.mode,
                degraded_reason=degraded_reason,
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


def _with_degrade_notice(event: ResultEvent, reason: str) -> ResultEvent:
    note = (
        f"{DEGRADE_MESSAGES[reason]} AI 설명 없이, 코드가 공식 자료로 만든 판정과 근거만 보여 준다."
    )
    report = event.report.model_copy(
        update={"uncertainty_notes": [note, *event.report.uncertainty_notes]}
    )
    return ResultEvent(report=report, degraded_reason=reason)
