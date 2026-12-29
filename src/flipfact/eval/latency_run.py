"""지연·비용 측정: 평가 케이스를 서비스 경로로 반복해 돌리고 원장 항목을 모은다 (ADR-054).

품질을 채점하지 않는다. 웹 앱과 같은 `GuardedAnalysis`를 거치므로 원장에 남는 값이 곧 측정값이다.
첫 요청(그래프 컴파일, 지연 로딩)은 결과에 넣지 않는다.
비용 상한을 넘을 수 있는 요청은 시작하지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel

from flipfact import config
from flipfact.eval.report_cases import ReportCase
from flipfact.observability.ledger import LedgerEntry, RequestLedger
from flipfact.service.guarded import GuardedAnalysis, ServiceFactory
from flipfact.service.limits import UsageLimiter, UsageLimits
from flipfact.service.models import AnalysisRequest, Mode

_NO_LIMIT = 1_000_000


class Measurement(BaseModel):
    entries: list[LedgerEntry]
    spent_usd: float
    stopped: str | None = None  # "cap" 또는 AI 없이 내려간 이유. 끝까지 돌았으면 None


class _Collector(RequestLedger):
    def __init__(self) -> None:
        super().__init__()
        self.entries: list[LedgerEntry] = []

    def record(self, entry: LedgerEntry) -> None:
        self.entries.append(entry)


def measure(
    factory: ServiceFactory,
    cases: Sequence[ReportCase],
    *,
    mode: Mode,
    repeats: int,
    cap_usd: float,
    per_request_usd: float = config.SERVICE_LIMIT_REQUEST_COST_USD,
) -> Measurement:
    ledger = _Collector()
    limiter = UsageLimiter(
        UsageLimits(
            daily_total=_NO_LIMIT,
            session_total=_NO_LIMIT,
            daily_cost_usd=cap_usd,
            request_cost_usd=per_request_usd,
        )
    )
    GuardedAnalysis(limiter, factory).run(_request(cases[0], "deterministic"), None)  # 예열
    app = GuardedAnalysis(limiter, factory, ledger=ledger)
    spent, stopped = 0.0, None
    for case in [c for _ in range(repeats) for c in cases]:
        if mode == "full" and spent + per_request_usd > cap_usd:
            stopped = "cap"
            break
        app.run(_request(case, mode), None)
        last = ledger.entries[-1]
        spent += last.cost_usd
        if last.degraded_reason:
            stopped = last.degraded_reason
            break
    return Measurement(entries=ledger.entries, spent_usd=spent, stopped=stopped)


def _request(case: ReportCase, mode: Mode) -> AnalysisRequest:
    return AnalysisRequest(text=case.ingredients_text, question=case.question, mode=mode)
