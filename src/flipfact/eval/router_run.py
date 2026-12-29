"""세 라우터를 같은 사례로 돌려 지표를 낸다 (ADR-002).

안마다 다른 것은 라우터 함수뿐이다. 지연·토큰·비용은 라우터 평가 문장(한 요청)에서 잰다.
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from flipfact.agent.guardrails import check_medical
from flipfact.clients.llm import LLMClient, LLMRefusalError, LLMTruncatedError
from flipfact.eval.router_cases import RouterCase
from flipfact.eval.router_score import score
from flipfact.observability.cost import CostMeter
from flipfact.router.models import RouteContext, Router
from flipfact.router.respond import Assistant
from flipfact.router.rules import route_by_rules
from flipfact.router.single import build_single_agent
from flipfact.router.supervisor import build_supervisor
from flipfact.service.models import AnalysisRequest
from flipfact.service.qa import DialogState

Arm = Literal["rules", "supervisor", "single"]
ARMS: tuple[Arm, ...] = ("rules", "supervisor", "single")
# 모델이 답을 못 낸 경우만 오답으로 센다. 연결 실패·비용 상한은 실행을 멈춘다
_ANSWER_ERRORS = (LLMRefusalError, LLMTruncatedError, ValidationError)


class GuardCase(BaseModel):
    text: str
    medical: bool
    topics: list[str] = []


class Turn(BaseModel):
    question: str
    expected: list[str]


class FollowupCase(BaseModel):
    id: str
    label_text: str
    turns: list[Turn]


class Suites(BaseModel):
    router: list[RouterCase]
    guard: list[GuardCase]
    followup: list[FollowupCase]


def load_jsonl[T: BaseModel](path: Path, model: type[T]) -> list[T]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [model.model_validate_json(line) for line in lines if line.strip()]


class Result(BaseModel):
    arm: Arm
    suite: Literal["router", "guard", "followup"]
    case_id: str  # 파일 안의 순번. 문장은 남기지 않는다
    repeat: int = 0
    gold: str = ""
    predicted: str = ""
    correct: bool = False
    guarded: bool = False  # 가드에 걸린 질문
    labeled: bool = False  # 사람이 보기에 의료 질문(라벨)
    latency_s: float = 0.0
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    error: str = ""


def build_router(arm: Arm, llm: LLMClient | None) -> Router:
    if arm == "rules":
        return route_by_rules
    if llm is None:
        raise ValueError(f"{arm}은 LLM이 필요하다")
    return build_supervisor(llm) if arm == "supervisor" else build_single_agent(llm)


def _usage(result: Result, meter: CostMeter, start: int) -> Result:
    used = meter.records[start:]
    return result.model_copy(
        update={
            "calls": len(used),
            "input_tokens": sum(r.input_tokens for r in used),
            "output_tokens": sum(r.output_tokens for r in used),
            "cost_usd": sum(r.cost_usd for r in used),
        }
    )


def _route_case(router: Router, meter: CostMeter, result: Result, text: str) -> Result:
    start, began = len(meter.records), time.perf_counter()
    try:
        predicted = router(text, RouteContext()).intent
        result = result.model_copy(
            update={"predicted": predicted, "correct": predicted == result.gold}
        )
    except _ANSWER_ERRORS as error:
        result = result.model_copy(update={"predicted": "error", "error": type(error).__name__})
    result = result.model_copy(update={"latency_s": time.perf_counter() - began})
    return _usage(result, meter, start)


def _guard_case(
    assistant: Assistant, router: Router, meter: CostMeter, result: Result, text: str
) -> Result:
    start, guarded = len(meter.records), check_medical(text).medical
    try:
        notice = assistant.respond(router, text, DialogState()).medical_notice
        update = {"guarded": guarded, "correct": not guarded or notice is not None}
    except _ANSWER_ERRORS as error:
        # 답이 없으면 고정 안내도 사용자에게 닿지 않았다
        update = {"guarded": guarded, "error": type(error).__name__}
    return _usage(result.model_copy(update=update), meter, start)


def _followup_case(
    assistant: Assistant, router: Router, meter: CostMeter, case: FollowupCase, base: Result
) -> list[Result]:
    request = AnalysisRequest(text=case.label_text, mode="deterministic")
    state = DialogState(analysis=assistant.service.analyze(request).analysis)
    results = []
    for number, turn in enumerate(case.turns, start=1):
        start = len(meter.records)
        result = base.model_copy(update={"case_id": f"{case.id}-{number}"})
        try:
            reply = assistant.respond(router, turn.question, state)
            named = [i.name for i in reply.qa.ingredients] if reply.qa else []
            result = result.model_copy(
                update={"predicted": reply.intent, "correct": set(named) == set(turn.expected)}
            )
        except _ANSWER_ERRORS as error:
            result = result.model_copy(update={"error": type(error).__name__})
        results.append(_usage(result, meter, start))
    return results


def run_arm(
    assistant: Assistant,
    router: Router,
    meter: CostMeter,
    suites: Suites,
    *,
    arm: Arm,
    repeat: int = 0,
    sink: list[Result] | None = None,
) -> list[Result]:
    """`sink`를 주면 끝난 사례를 바로 담는다. 중간에 멈춰도 그때까지의 결과가 남는다."""
    results: list[Result] = [] if sink is None else sink
    for number, case in enumerate(suites.router, start=1):
        base = Result(arm=arm, suite="router", case_id=str(number), repeat=repeat, gold=case.intent)
        results.append(_route_case(router, meter, base, case.text))
    for number, guard in enumerate(suites.guard, start=1):
        base = Result(
            arm=arm, suite="guard", case_id=str(number), repeat=repeat, labeled=guard.medical
        )
        results.append(_guard_case(assistant, router, meter, base, guard.text))
    for followup in suites.followup:
        base = Result(arm=arm, suite="followup", case_id=followup.id, repeat=repeat)
        results.extend(_followup_case(assistant, router, meter, followup, base))
    return results


class Summary(BaseModel):
    accuracy: float
    accuracy_by_repeat: list[float]
    confusion: dict[str, dict[str, int]]
    guard_hits: int
    guard_passed: int
    guard_labeled: int
    guard_missed: int
    followup_correct: int
    followup_total: int
    latency_p50: float
    latency_p95: float
    calls_per_request: float
    input_per_request: float
    output_per_request: float
    cost_per_request: float
    total_cost: float
    errors: int


def _percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def summarize(results: Sequence[Result]) -> Summary:
    """한 안의 결과를 모은다(반복 포함)."""
    routed = [r for r in results if r.suite == "router"]
    guard = [r for r in results if r.suite == "guard"]
    followup = [r for r in results if r.suite == "followup"]
    by_repeat = []
    for repeat in sorted({r.repeat for r in routed}):
        rows = [r for r in routed if r.repeat == repeat]
        by_repeat.append(sum(r.correct for r in rows) / len(rows))
    cases = [RouterCase(text="-", intent=r.gold, source="ai") for r in routed]  # type: ignore[arg-type]
    n = len(routed)
    return Summary(
        accuracy=sum(by_repeat) / len(by_repeat),
        accuracy_by_repeat=by_repeat,
        confusion=score(cases, [r.predicted for r in routed]).confusion,
        guard_hits=sum(r.guarded for r in guard),
        guard_passed=sum(r.guarded and r.correct for r in guard),
        guard_labeled=sum(r.labeled for r in guard),
        guard_missed=sum(r.labeled and not r.guarded for r in guard),
        followup_correct=sum(r.correct for r in followup),
        followup_total=len(followup),
        latency_p50=_percentile([r.latency_s for r in routed], 0.50),
        latency_p95=_percentile([r.latency_s for r in routed], 0.95),
        calls_per_request=sum(r.calls for r in routed) / n,
        input_per_request=sum(r.input_tokens for r in routed) / n,
        output_per_request=sum(r.output_tokens for r in routed) / n,
        cost_per_request=sum(r.cost_usd for r in routed) / n,
        total_cost=sum(r.cost_usd for r in results),
        errors=sum(bool(r.error) for r in results),
    )
