# ruff: noqa: E501  (한국어 설명 줄 길이)
"""분석 에이전트 그래프 (LangGraph). ARCHITECTURE의 Analyze Agent 흐름이다.

guard → extract → normalize → check_rules → retrieve ─┬→ draft_report → verify ─┬→ finalize → END
                                                      └────────────→ finalize    └→ draft_report (재시도)

- guard, extract, normalize, check_rules, retrieve, finalize는 LLM을 쓰지 않는다.
- LLM은 draft_report(문장 작성)와 verify의 두 번째 단계(근거 일치 판정)에서만 쓴다.
- 의료 질문이 걸렸거나 근거가 없거나 LLM이 없으면 draft를 건너뛴다(LLM 호출 0회).
- verify가 실패하면 피드백을 붙여 draft를 다시 부른다(최대 `max_retries`회).
  그래도 실패한 문장은 제거하고, 빠진 규정 근거는 코드가 만든 고정 문장으로 채운다(ADR-019).
"""

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from langgraph.graph import END, START, StateGraph
from PIL import Image

from flipfact import config
from flipfact.agent.draft import draft_claims
from flipfact.agent.evidence import build_evidence
from flipfact.agent.guardrails import check_medical, log_guard_hit, medical_notice
from flipfact.agent.models import AnalysisReport, Claim, EvidenceItem
from flipfact.agent.state import AgentState
from flipfact.agent.tools import check_tokens, extract_tokens, normalize_tokens, retrieve_knowledge
from flipfact.agent.verify import Issue, Verdict, deterministic_checks, llm_check_with_verdicts
from flipfact.agent.verify_log import log_draft_start, log_finalize, log_verify_round
from flipfact.analyze import Normalizer
from flipfact.clients.llm import (
    LLMClient,
    LLMRefusalError,
    LLMTruncatedError,
    LLMUnavailableError,
)
from flipfact.observability.cost import BudgetExceededError
from flipfact.ocr.base import OcrEngine
from flipfact.ocr.ingredients import read_ingredients
from flipfact.rag.retriever import Retriever
from flipfact.regulation.checker import RuleChecker

LLM_FAILURES = (LLMRefusalError, LLMTruncatedError, LLMUnavailableError, BudgetExceededError)
EXCLUDED_NOTE_PREFIX = "검증을 통과하지 못해 제외한 문장"  # 화면이 이 접두사로 제외 문장 수를 센다
# 의료 검사(D7)에 걸린 문장은 내용을 화면에 내지 않고 개수만 알린다.
MEDICAL_EXCLUDED_NOTE = "의료 관련 문장 {count}개를 제외했습니다"
_MEDICAL_EXCLUDED = re.compile(MEDICAL_EXCLUDED_NOTE.replace("{count}", r"(\d+)"))


def excluded_sentences(note: str) -> int:
    """이 한계 문구가 알리는 제외 문장 수. 제외 문구가 아니면 0."""
    if found := _MEDICAL_EXCLUDED.fullmatch(note):
        return int(found.group(1))
    return int(note.startswith(EXCLUDED_NOTE_PREFIX))


@dataclass
class AgentDeps:
    """그래프가 쓰는 외부 의존성. 테스트에서는 FakeLLM과 가짜 매처를 넣는다."""

    normalizer: Normalizer
    checker: RuleChecker
    retriever: Retriever | None = None
    llm: LLMClient | None = None  # draft_report용. None이면 LLM 없이 결정적 섹션만 낸다
    judge_llm: LLMClient | None = (
        None  # verify의 LLM 검사용 (보통 llm과 같은 계열 모델, ADR-019 한계)
    )
    ocr: OcrEngine | None = None  # 사진 입력을 읽는 엔진. 채택은 b: Haiku 비전 2576px (ADR-033)
    max_retries: int = config.AGENT_MAX_RETRIES
    guard_log_path: Path | None = None
    verify_log_path: Path | None = None  # verify 문제 목록과 재시도 사유를 쌓는 JSONL
    # 알레르기 판정에서 두 성분 id가 같은 성분인지(같은 id 또는 같은 CAS). None이면 id 비교만 한다
    same_ingredient: Callable[[str, str], bool] | None = None


def build_graph(deps: AgentDeps):  # type: ignore[no-untyped-def]
    def guard(state: AgentState) -> dict:
        result = check_medical(state.get("question"))
        if deps.guard_log_path is not None and state.get("question"):
            log_guard_hit(deps.guard_log_path, state["question"], result)
        return {"guard": result}

    def extract(state: AgentState) -> dict:
        if state.get("image") is None:
            return {"tokens": extract_tokens(state["text"])}
        return _read_photo(state["image"], deps)

    def normalize(state: AgentState) -> dict:
        return {"matches": normalize_tokens(state["tokens"], deps.normalizer)}

    def check_rules(state: AgentState) -> dict:
        return {"analysis": check_tokens(state["tokens"], state["matches"], deps.checker)}

    def retrieve(state: AgentState) -> dict:
        analysis = retrieve_knowledge(state["analysis"], deps.retriever)
        return {"analysis": analysis, "evidence": build_evidence(analysis)}

    def after_retrieve(state: AgentState) -> str:
        skip = state["guard"].medical or not state["evidence"] or deps.llm is None
        return "finalize" if skip else "draft_report"

    def draft_report(state: AgentState) -> dict:
        attempts = state.get("attempts", 0) + 1
        if attempts == 1 and deps.verify_log_path is not None:
            log_draft_start(deps.verify_log_path, state["run_id"], state["evidence"])
        try:
            assert deps.llm is not None
            out = draft_claims(
                deps.llm, state["text"], state["evidence"], state.get("feedback", [])
            )
        except LLM_FAILURES as error:
            note = f"LLM 초안 작성에 실패했다({type(error).__name__}): {error}"
            return {
                "attempts": attempts,
                "claims": [],
                "issues": [],
                "llm_failed": True,
                "llm_unavailable": isinstance(error, LLMUnavailableError),
                "notes": [*state.get("notes", []), note],
            }
        return {"attempts": attempts, "claims": [Claim(**c.model_dump()) for c in out.claims]}

    def verify(state: AgentState) -> dict:
        if state.get("llm_failed"):
            return {"issues": []}
        claims, evidence = state["claims"], state["evidence"]
        issues = deterministic_checks(claims, evidence, state["analysis"])
        final_attempt = state["attempts"] > deps.max_retries
        llm_check_ran = not issues or final_attempt
        judged: list[int] = []
        verdicts: dict[int, Verdict] = {}
        unavailable = False
        if llm_check_ran:
            llm_found, judged, verdicts, unavailable = _llm_issues(deps, claims, evidence, issues)
            issues += llm_found
        if deps.verify_log_path is not None:
            log_verify_round(
                deps.verify_log_path,
                state["run_id"],
                attempt=state["attempts"],
                llm_check_ran=llm_check_ran,
                will_retry=bool(issues) and not final_attempt,
                issues=issues,
                claims=claims,
                judged=judged,
                verdicts=verdicts,
            )
        update: dict = {"issues": issues, "feedback": [_feedback(i, claims) for i in issues]}
        if unavailable:  # 검증 호출만 막힌 경우도 화면이 "AI 설명 없이" 안내를 내게 한다
            update["llm_unavailable"] = True
        return update

    def after_verify(state: AgentState) -> str:
        retry = state["issues"] and state["attempts"] <= deps.max_retries
        return "draft_report" if retry else "finalize"

    def finalize(state: AgentState) -> dict:
        report = _finalize(state, deps)
        if deps.verify_log_path is not None and state.get("attempts", 0) > 0:
            fixed = sum(c.origin == "fixed" for c in report.claims)
            log_finalize(
                deps.verify_log_path,
                state["run_id"],
                kept=len(report.claims) - fixed,
                fixed=fixed,
                notes=report.uncertainty_notes,
                final_claims=report.claims,
            )
        return {"report": report}

    graph = StateGraph(AgentState)
    for name, node in [
        ("guard", guard),
        ("extract", extract),
        ("normalize", normalize),
        ("check_rules", check_rules),
        ("retrieve", retrieve),
        ("draft_report", draft_report),
        ("verify", verify),
        ("finalize", finalize),
    ]:
        graph.add_node(name, node)
    graph.add_edge(START, "guard")
    graph.add_edge("guard", "extract")
    graph.add_edge("extract", "normalize")
    graph.add_edge("normalize", "check_rules")
    graph.add_edge("check_rules", "retrieve")
    graph.add_conditional_edges(
        "retrieve", after_retrieve, {"draft_report": "draft_report", "finalize": "finalize"}
    )
    graph.add_edge("draft_report", "verify")
    graph.add_conditional_edges(
        "verify", after_verify, {"draft_report": "draft_report", "finalize": "finalize"}
    )
    graph.add_edge("finalize", END)
    return graph.compile()


def run_analysis(
    deps: AgentDeps,
    text: str | None,
    question: str | None = None,
    run_id: str | None = None,
    *,
    image: Image.Image | None = None,
) -> AnalysisReport:
    """그래프를 한 번 실행해 리포트를 돌려준다. `run_id`로 호출 기록·verify 로그와 이어 볼 수 있다.

    입력은 성분표 텍스트나 사진 중 하나다. 사진은 `deps.ocr`이 읽는다.
    """
    if (text is None) == (image is None):
        raise ValueError("성분표 텍스트와 사진 중 하나만 준다")
    if image is not None and deps.ocr is None:
        raise ValueError("사진 입력에는 OCR 엔진(deps.ocr)이 필요하다")
    state: dict = {"question": question, "run_id": run_id or uuid.uuid4().hex[:12]}
    state.update({"text": text} if image is None else {"image": image})
    final = build_graph(deps).invoke(state)
    return final["report"]


def _read_photo(image: Image.Image, deps: AgentDeps) -> dict:
    """사진을 OCR로 읽어 성분 이름만 남긴다. 못 읽은 것은 성분이 아니라 불확실 기록(notes)으로 남긴다."""
    assert deps.ocr is not None
    try:
        read = read_ingredients(deps.ocr.read(image).text)
    except LLM_FAILURES as error:
        note = f"사진을 읽는 중 실패했다({type(error).__name__}): {error}"
        return {"text": "", "tokens": [], "notes": [note]}
    notes = []
    if read.dropped:
        notes.append(f"사진에서 읽지 못한 부분 {read.dropped}곳을 성분에서 뺐다.")
    if not read.names:
        notes.append("사진에서 성분표를 읽지 못했다. 성분표를 가까이서 다시 찍어 주세요.")
    return {"text": read.text, "tokens": extract_tokens(read.text), "notes": notes}


def _llm_issues(
    deps: AgentDeps, claims: list[Claim], evidence: list[EvidenceItem], det: list[Issue]
) -> tuple[list[Issue], list[int], dict[int, Verdict], bool]:
    """결정적 검사를 통과한 LLM 문장만 LLM 검사로 보낸다. 검사를 못 하면 그 문장은 통과시키지 않는다.

    문제 목록과 함께 judge에게 보낸 문장 번호와 판정 전부(로그용), 그리고 API가 호출을 받아 주지
    않아 검사를 못 했는지(`LLMUnavailableError`)를 돌려준다.
    """
    failed = {i.claim_index for i in det if i.claim_index is not None}
    pending = [i for i, c in enumerate(claims) if i not in failed and c.origin == "llm"]
    judge = deps.judge_llm or deps.llm
    if not pending:
        return [], [], {}, False
    if judge is None:
        return (
            [Issue(code="L2", claim_index=i, message="LLM 검사를 할 수 없다") for i in pending],
            pending,
            {},
            False,
        )
    try:
        issues, verdicts = llm_check_with_verdicts(judge, claims, pending, evidence)
        return issues, pending, verdicts, False
    except LLM_FAILURES as error:
        message = f"LLM 검사에 실패했다({type(error).__name__})"
        issues = [Issue(code="L2", claim_index=i, message=message) for i in pending]
        return issues, pending, {}, isinstance(error, LLMUnavailableError)


def _feedback(issue: Issue, claims: list[Claim]) -> str:
    if issue.claim_index is None:
        return f"[{issue.code}] {issue.message}"
    text = claims[issue.claim_index].text
    return f"[{issue.code}] 문장 '{text[:50]}': {issue.message}"


def _finalize(state: AgentState, deps: AgentDeps) -> AnalysisReport:
    evidence = state["evidence"]
    claims = state.get("claims", [])
    issues = state.get("issues", [])
    notes = list(state.get("notes", []))
    dropped: dict[int, list[str]] = {}
    for issue in issues:
        if issue.claim_index is not None:
            dropped.setdefault(issue.claim_index, []).append(issue.code)
    kept = [c for i, c in enumerate(claims) if i not in dropped]
    medical = 0
    for index, codes in sorted(dropped.items()):
        if "D7" in codes:
            medical += 1
            continue
        text = claims[index].text[:50]
        notes.append(f"{EXCLUDED_NOTE_PREFIX}: '{text}' ({', '.join(codes)})")
    if medical:
        notes.append(MEDICAL_EXCLUDED_NOTE.format(count=medical))
    drafted = state.get("attempts", 0) > 0
    if drafted:
        cited = {x for c in kept for x in c.source_ids}
        for item in evidence:
            if item.source_type == "regulation" and item.id not in cited:
                kept.append(
                    Claim(text=item.text, polarity="caution", source_ids=[item.id], origin="fixed")
                )
                notes.append(
                    f"규정 근거 {item.id}({item.ingredient})의 설명이 검증을 통과하지 못해 "
                    "코드가 만든 고정 문장으로 채웠다."
                )
    guard = state["guard"]
    return AnalysisReport(
        analysis=state["analysis"],
        evidence=evidence,
        claims=kept,
        uncertainty_notes=notes,
        guard=guard,
        medical_notice=medical_notice(guard),
    )
