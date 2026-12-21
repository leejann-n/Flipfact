"""예시 리포트 생성. 실제 서비스와 같은 경로(`AnalysisService`)로 만들고 생성 조건을 함께 담는다.

- 실제 호출 여부와 비용 상한은 호출하는 쪽(스크립트)이 정한다. 이 모듈은 받은 팩토리·예산만 쓴다.
- LLM 설명이 없는 리포트(한도·예산으로 내려간 결정적 리포트)는 저장하지 않고 에러로 거부한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from flipfact import config
from flipfact.agent.draft import DRAFT_PROMPT, build_draft_messages
from flipfact.agent.evidence import build_evidence
from flipfact.agent.graph import AgentDeps
from flipfact.agent.tools import check_tokens, extract_tokens, normalize_tokens, retrieve_knowledge
from flipfact.agent.verify import VERIFY_PROMPT
from flipfact.clients.llm import estimate_tokens
from flipfact.demo.integrity import content_digest
from flipfact.demo.models import DemoExample, DemoRequest, DemoSpec, GenerationInfo
from flipfact.observability.cost import BudgetGuard, CostMeter, cost_usd
from flipfact.service.guarded import ServiceFactory
from flipfact.service.ingredients import DataInfo
from flipfact.service.models import AnalysisRequest, ResultEvent


class DemoGenerationError(RuntimeError):
    """예시로 저장할 수 없는 결과."""


@dataclass(frozen=True)
class GenerationEnvironment:
    commit_sha: str
    git_dirty: bool
    model: str
    judge_model: str


@dataclass(frozen=True)
class CostEstimate:
    evidence_count: int
    draft_input_tokens: int
    typical_usd: float  # 초안 1회 + 검증 1회
    worst_usd: float  # 재시도를 모두 쓰고 출력이 상한까지 간 경우


def generate_example(
    spec: DemoSpec,
    factory: ServiceFactory,
    meter: CostMeter,
    guard: BudgetGuard,
    *,
    info: DataInfo,
    env: GenerationEnvironment,
    today: date,
) -> DemoExample:
    """`meter`는 여러 예시가 공유할 수 있다(전체 상한용). 예시의 비용은 자기 호출분만 센다."""
    start = len(meter.records)
    request = AnalysisRequest(
        text=spec.text, question=spec.question, profile=spec.profile, mode="full"
    )
    result = _final_result(factory(meter, guard).stream(request))
    report = result.report
    if not any(claim.origin == "llm" for claim in report.claims):
        reasons = "; ".join(report.uncertainty_notes) or "이유 없음"
        raise DemoGenerationError(
            f"'{spec.id}': AI 설명(LLM 문장)이 없는 리포트라 예시로 저장하지 않는다. ({reasons})"
        )
    mine = meter.records[start:]
    demo_request = DemoRequest(text=spec.text, profile=spec.profile, question=spec.question)
    return DemoExample(
        id=spec.id,
        order=spec.order,
        title=spec.title,
        focus=spec.focus,
        request=demo_request,
        report=report,
        generation=GenerationInfo(
            model=env.model,
            judge_model=env.judge_model,
            draft_prompt=DRAFT_PROMPT,
            verify_prompt=VERIFY_PROMPT,
            commit_sha=env.commit_sha,
            git_dirty=env.git_dirty,
            data_snapshot=info.snapshot,
            notice_no=info.notice_no,
            effective_date=info.effective_date,
            generated_on=today.isoformat(),
            cost_usd=round(sum(r.cost_usd for r in mine), 6),
            llm_calls=len(mine),
            content_sha256=content_digest(demo_request, report),
            hash_basis="generated",
        ),
    )


def _final_result(events) -> ResultEvent:  # type: ignore[no-untyped-def]
    result = None
    for event in events:
        if isinstance(event, ResultEvent):
            result = event
    if result is None:
        raise DemoGenerationError("결과 이벤트가 없다")
    return result


def estimate_cost(spec: DemoSpec, deps: AgentDeps, *, model: str, judge_model: str) -> CostEstimate:
    """결정적 노드만 돌려 실제로 보낼 프롬프트 크기를 재고, **호출 없이** 비용을 추정한다."""
    tokens = extract_tokens(spec.text)
    analysis = retrieve_knowledge(
        check_tokens(tokens, normalize_tokens(tokens, deps.normalizer), deps.checker),
        deps.retriever,
    )
    evidence = build_evidence(analysis)
    if not evidence:
        return CostEstimate(0, 0, 0.0, 0.0)
    draft_in = estimate_tokens(
        "".join(m.content for m in build_draft_messages(spec.text, evidence))
    )
    judge_in = estimate_tokens("".join(e.text for e in evidence)) * 2 + 1500
    typical = cost_usd(model, draft_in, config.TYPICAL_DRAFT_OUTPUT_TOKENS) + cost_usd(
        judge_model, judge_in, config.TYPICAL_VERIFY_OUTPUT_TOKENS
    )
    worst_one = cost_usd(model, draft_in, config.DRAFT_MAX_OUTPUT_TOKENS) + cost_usd(
        judge_model, judge_in, config.VERIFY_MAX_OUTPUT_TOKENS
    )
    return CostEstimate(
        len(evidence), draft_in, typical, worst_one * (1 + config.AGENT_MAX_RETRIES)
    )
