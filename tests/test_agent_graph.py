"""분석 에이전트 그래프 경로 테스트. LLM은 전부 FakeLLM이다(실제 API 호출 없음)."""

import json
from pathlib import Path

import pytest
from PIL import Image

from flipfact.agent.graph import AgentDeps, build_graph, run_analysis
from flipfact.agent.models import DraftClaim, DraftOutput
from flipfact.agent.render import render_report
from flipfact.agent.verify import JudgeOutput, Verdict
from flipfact.analyze import analyze_text
from flipfact.clients.embedding import FakeEmbeddingClient
from flipfact.clients.llm import FakeLLM, LLMRefusalError, LLMTruncatedError
from flipfact.clients.vector_store import InMemoryVectorStore
from flipfact.normalize.models import MatchResult
from flipfact.observability.cost import BudgetExceededError
from flipfact.ocr.base import OcrEngine, OcrOutput
from flipfact.rag.build_index import build_index
from flipfact.rag.retriever import Retriever
from flipfact.regulation.checker import RuleChecker
from flipfact.regulation.index import RuleRecord


def rule(rule_id: str, annex: int, seq: int, name: str, limit: str | None = None) -> RuleRecord:
    return RuleRecord(
        id=rule_id,
        source_id=f"고시 별표 {annex} #{seq}",
        law_name="규정",
        notice_no="n",
        effective_date="2026-03-18",
        annex=annex,
        category="보존제" if annex == 2 else "",
        seq=seq,
        name=name,
        limit_raw=limit,
    )


RULES = [rule("a2-1", 2, 1, "페녹시에탄올", "1.0%"), rule("a1-1", 1, 1, "메탄올")]
IDS = {"페녹시에탄올": "i1", "메탄올": "i9"}
TEXT = "정제수, 페녹시에탄올, 메탄올"
KNOWLEDGE = """\
ingredient_id: i1
name_ko: 페녹시에탄올
sections:
  regulation:
    - text: 페녹시에탄올의 사용한도는 1.0%이다.
      source_url: https://law.example.kr/x
      source_title: 고시
      accessed: 2026-12-15
      evidence_locator: 별표
"""


class FakeNormalizer:
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        if raw == "이상한성분":  # 불확실한 정규화 (ADR-012)
            return MatchResult(
                raw=raw, ingredient_id="i1", stage="fuzzy", score=0.8, is_uncertain=True
            )
        ingredient_id = IDS.get(raw)
        return MatchResult(
            raw=raw,
            ingredient_id=ingredient_id,
            stage="exact" if ingredient_id else "none",
            score=1.0 if ingredient_id else 0.0,
        )


@pytest.fixture
def retriever(tmp_path: Path) -> Retriever:
    (tmp_path / "i1.yaml").write_text(KNOWLEDGE, encoding="utf-8")
    store, embedder = InMemoryVectorStore(), FakeEmbeddingClient()
    build_index(embedder, store, directory=tmp_path)
    return Retriever(embedder, store)


def make_deps(retriever: Retriever | None, llm: FakeLLM, judge: FakeLLM | None = None, **kw):  # type: ignore[no-untyped-def]
    checker = RuleChecker(RULES, master_names={"i1": "페녹시에탄올", "i9": "메탄올"})
    return AgentDeps(
        normalizer=FakeNormalizer(),
        checker=checker,
        retriever=retriever,
        llm=llm,
        judge_llm=judge or FakeLLM(),
        **kw,
    )


def claim(text: str, ids: list[str], polarity: str = "caution") -> DraftClaim:
    return DraftClaim(text=text, polarity=polarity, source_ids=ids)  # type: ignore[arg-type]


GOOD = DraftOutput(
    claims=[
        claim("페녹시에탄올은 별표 2 제한 항목이며 사용한도는 1.0%이다.", ["R1", "K1"]),
        claim("메탄올은 별표 1 금지 항목에 해당한다.", ["R2"]),
    ]
)


def supported(*indices: int) -> JudgeOutput:
    return JudgeOutput(verdicts=[Verdict(index=i, supported=True, reason="ok") for i in indices])


# --- 경로: 통과 -------------------------------------------------------------


def test_pass_path_uses_one_draft_and_one_judge_call(retriever: Retriever) -> None:
    llm, judge = FakeLLM([GOOD]), FakeLLM([supported(0, 1)])

    report = run_analysis(make_deps(retriever, llm, judge), TEXT)

    assert len(llm.calls) == 1 and len(judge.calls) == 1
    assert [c.origin for c in report.claims] == ["llm", "llm"]
    assert report.uncertainty_notes == []
    ids = {e.id: e for e in report.evidence}
    assert set(ids) == {"R1", "K1", "R2"}
    assert ids["K1"].url == "https://law.example.kr/x"


def test_report_keeps_deterministic_sections_and_footnotes(retriever: Retriever) -> None:
    report = run_analysis(make_deps(retriever, FakeLLM([GOOD]), FakeLLM([supported(0, 1)])), TEXT)

    text = render_report(report)

    assert "별표에서 확인된 금지·제한 성분 토큰 2개" in text  # 코드가 만든 요약 그대로
    assert "[R1][K1]" in text and "[R2]" in text
    assert "고시 별표 2 #1" in text  # 근거 목록의 출처
    assert "의학적 진단이 아닙니다" in text


# --- 경로: 재시도 ------------------------------------------------------------


def test_missing_violation_triggers_retry_with_feedback(retriever: Retriever) -> None:
    incomplete = DraftOutput(claims=[GOOD.claims[0]])  # R2 누락 (D3)
    llm, judge = FakeLLM([incomplete, GOOD]), FakeLLM([supported(0, 1)])

    report = run_analysis(make_deps(retriever, llm, judge), TEXT)

    assert len(llm.calls) == 2
    assert "R2" in llm.calls[1].messages[1].content  # 피드백이 두 번째 요청에 붙었다
    assert "검증 피드백" in llm.calls[1].messages[1].content
    assert len(judge.calls) == 1  # 결정적 검사에 실패한 초안에는 LLM 검사를 쓰지 않는다(비용)
    assert report.uncertainty_notes == []


def test_llm_judge_rejection_triggers_retry(retriever: Retriever) -> None:
    rejected = JudgeOutput(
        verdicts=[
            Verdict(index=0, supported=True, reason="ok"),
            Verdict(index=1, supported=False, reason="근거에 없는 사실"),
        ]
    )
    llm, judge = FakeLLM([GOOD, GOOD]), FakeLLM([rejected, supported(0, 1)])

    report = run_analysis(make_deps(retriever, llm, judge), TEXT)

    assert len(llm.calls) == 2 and len(judge.calls) == 2
    assert "근거에 없는 사실" in llm.calls[1].messages[1].content
    assert len(report.claims) == 2


# --- 경로: 재시도 소진 후 제거·고정 문장 --------------------------------------------


def test_exhausted_retries_drop_bad_claims_and_fill_with_fixed_sentence(
    retriever: Retriever,
) -> None:
    bad = DraftOutput(
        claims=[
            GOOD.claims[0],
            claim("메탄올은 흔히 용제로 쓰인다.", ["R9"]),  # 존재하지 않는 근거 id (D2)
        ]
    )
    llm = FakeLLM([bad, bad, bad])  # 처음 + 재시도 2회
    judge = FakeLLM([supported(0)])  # 마지막에 살아남은 문장 0번만 LLM 검사

    report = run_analysis(make_deps(retriever, llm, judge, max_retries=2), TEXT)

    assert len(llm.calls) == 3
    assert [c.origin for c in report.claims] == ["llm", "fixed"]
    assert all("R9" not in c.source_ids for c in report.claims)
    assert report.claims[1].source_ids == ["R2"] and "금지" in report.claims[1].text
    assert any("제외한 문장" in n and "D2" in n for n in report.uncertainty_notes)
    assert any("R2" in n and "고정 문장" in n for n in report.uncertainty_notes)


class RefusingJudge(FakeLLM):
    def complete_structured(self, messages, schema):  # type: ignore[no-untyped-def]
        raise LLMRefusalError("refusal")


def test_claims_the_judge_could_not_check_are_not_passed_through(retriever: Retriever) -> None:
    """LLM 검사를 못 하면(거부·예산 등) 그 문장은 검증된 것이 아니므로 고정 문장으로 바꾼다."""
    deps = make_deps(retriever, FakeLLM([GOOD, GOOD, GOOD]), RefusingJudge())

    report = run_analysis(deps, TEXT)

    assert [c.origin for c in report.claims] == ["fixed", "fixed"]
    assert any("L2" in n for n in report.uncertainty_notes)


# --- LLM 없이 건너뛰는 경우 ------------------------------------------------------


def test_no_flagged_ingredient_means_no_llm_call(retriever: Retriever) -> None:
    llm = FakeLLM([])  # 응답이 없다: 호출하면 FakeLLMExhaustedError

    report = run_analysis(make_deps(retriever, llm), "정제수, 글리세린")

    assert llm.calls == [] and report.claims == [] and report.evidence == []
    assert "별표에서 확인된 금지·제한 성분 토큰 0개" in render_report(report)


def test_agent_without_llm_still_returns_deterministic_report(retriever: Retriever) -> None:
    deps = make_deps(retriever, FakeLLM([]))
    deps.llm = None

    report = run_analysis(deps, TEXT)

    assert report.claims == [] and len(report.evidence) == 3
    assert "페녹시에탄올" in render_report(report)


def test_first_four_nodes_equal_analyze_text_and_use_no_llm(retriever: Retriever) -> None:
    deps = make_deps(retriever, FakeLLM([]))
    deps.llm = None  # draft를 건너뛰면 LLM은 한 번도 쓰이지 않는다. 앞 네 노드만 비교한다.

    final = build_graph(deps).invoke({"text": TEXT, "question": None})
    direct = analyze_text(TEXT, deps.normalizer, deps.checker, retriever)

    assert final["analysis"] == direct


# --- ADR-012: 검사하지 못한 토큰 ----------------------------------------------------


def test_unchecked_token_is_reported_with_candidates_and_cannot_be_cited(
    retriever: Retriever,
) -> None:
    text = "페녹시에탄올, 이상한성분"
    cites_candidate = DraftOutput(
        claims=[
            claim("페녹시에탄올은 별표 2 제한 항목이며 사용한도는 1.0%이다.", ["R1", "K1"]),
            claim("이상한성분은 아마 페녹시에탄올일 것이다.", ["R1"]),  # D4: 후보를 판단처럼 언급
        ]
    )
    llm = FakeLLM([cites_candidate, cites_candidate, cites_candidate])
    judge = FakeLLM([supported(0)])

    report = run_analysis(make_deps(retriever, llm, judge), text)

    assert [t.check.status for t in report.analysis.tokens] == ["confirmed", "unchecked"]
    assert report.analysis.tokens[1].check.candidates == ["페녹시에탄올", "i9"][:1]
    assert all("이상한성분" not in c.text for c in report.claims)
    assert any("D4" in n for n in report.uncertainty_notes)
    rendered = render_report(report)
    assert "△ 검사하지 못함: 이상한성분" in rendered
    assert "후보: 페녹시에탄올 — 참고, 판정 아님" in rendered


def test_safety_assertion_check_applies_only_to_llm_claims(retriever: Retriever) -> None:
    unsafe = DraftOutput(
        claims=[
            claim("페녹시에탄올은 안전합니다.", ["R1"]),
            claim("메탄올은 별표 1 금지 항목에 해당한다.", ["R2"]),
        ]
    )
    llm = FakeLLM([unsafe, unsafe, unsafe])
    judge = FakeLLM([supported(1)])

    report = run_analysis(make_deps(retriever, llm, judge), TEXT)

    texts = " ".join(c.text for c in report.claims)
    assert "안전합니다" not in texts  # LLM이 쓴 단정은 제거됐다
    fixed = [c for c in report.claims if c.origin == "fixed"]
    assert fixed and "사용한도" in fixed[0].text  # 고정 문장은 D5 대상이 아니다
    assert "검사하지 못한 토큰 0개" in render_report(report)  # 고정 요약 형식 유지


# --- LLM 실패는 조용히 넘기지 않는다 ------------------------------------------------


class RefusingLLM(FakeLLM):
    def complete_structured(self, messages, schema):  # type: ignore[no-untyped-def]
        raise LLMRefusalError("refusal")


class OverBudgetLLM(FakeLLM):
    def complete_structured(self, messages, schema):  # type: ignore[no-untyped-def]
        raise BudgetExceededError("상한 초과")


@pytest.mark.parametrize("llm_cls", [RefusingLLM, OverBudgetLLM])
def test_llm_failure_degrades_to_fixed_sentences_and_records_the_reason(
    retriever: Retriever, llm_cls: type[FakeLLM]
) -> None:
    report = run_analysis(make_deps(retriever, llm_cls()), TEXT)

    assert [c.origin for c in report.claims] == ["fixed", "fixed"]
    assert any("LLM 초안 작성에 실패" in n for n in report.uncertainty_notes)


# --- 의료 가드레일 --------------------------------------------------------------


def test_medical_question_gets_fixed_notice_without_any_llm_call(
    retriever: Retriever, tmp_path: Path
) -> None:
    llm, judge = FakeLLM([]), FakeLLM([])
    log = tmp_path / "guard.jsonl"
    deps = make_deps(retriever, llm, judge, guard_log_path=log)

    report = run_analysis(deps, TEXT, question="임신 중인데 이 제품 써도 돼요?")

    assert llm.calls == [] and judge.calls == []
    assert report.guard.medical and report.guard.topics == ["임신·수유"]
    assert report.medical_notice and "의사·약사" in report.medical_notice
    assert report.claims == []
    assert "별표에서 확인된 금지·제한 성분 토큰 2개" in render_report(report)  # 규정 사실은 그대로
    (row,) = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert row["matched"] == ["임신"] and "임신 중인데" in row["question"]


def test_non_medical_question_is_not_logged(retriever: Retriever, tmp_path: Path) -> None:
    log = tmp_path / "guard.jsonl"
    deps = make_deps(retriever, FakeLLM([GOOD]), FakeLLM([supported(0, 1)]), guard_log_path=log)

    report = run_analysis(deps, TEXT, question="향이 강한 성분이 있나요?")

    assert not report.guard.medical and not log.exists()


def test_graph_can_be_drawn_as_mermaid(retriever: Retriever) -> None:
    mermaid = build_graph(make_deps(retriever, FakeLLM([]))).get_graph().draw_mermaid()

    for node in [
        "guard",
        "extract",
        "normalize",
        "check_rules",
        "retrieve",
        "draft_report",
        "verify",
    ]:
        assert node in mermaid


# --- verify 로그 (#5) ---------------------------------------------------------


def read_log(path: Path) -> list[dict]:  # type: ignore[type-arg]
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_verify_log_records_issues_and_the_reason_for_each_retry(
    retriever: Retriever, tmp_path: Path
) -> None:
    """재시도가 있었다면 왜였는지(어느 검사가 어느 문장을 잡았나) 로그만 보고 알 수 있어야 한다."""
    log = tmp_path / "logs" / "verify.jsonl"
    incomplete = DraftOutput(claims=[GOOD.claims[0]])  # R2 누락 (D3)
    deps = make_deps(
        retriever, FakeLLM([incomplete, GOOD]), FakeLLM([supported(0, 1)]), verify_log_path=log
    )

    run_analysis(deps, TEXT, run_id="run-1")

    rounds = [r for r in read_log(log) if r["event"] == "verify"]
    assert [r["attempt"] for r in rounds] == [1, 2]
    first, second = rounds
    assert first["run_id"] == "run-1"
    assert first["will_retry"] is True and first["llm_check_ran"] is False
    assert first["issue_codes"] == ["D3"]
    assert first["issues"][0]["evidence_id"] == "R2"
    assert second["will_retry"] is False and second["issues"] == []
    assert second["llm_check_ran"] is True
    final = [r for r in read_log(log) if r["event"] == "finalize"][0]
    assert final["llm_claims"] == 2 and final["fixed_claims"] == 0


def test_verify_log_keeps_the_claim_text_and_drop_reason_after_final_failure(
    retriever: Retriever, tmp_path: Path
) -> None:
    log = tmp_path / "verify.jsonl"
    bad = DraftOutput(claims=[claim("페녹시에탄올은 안전합니다.", ["R1"]), GOOD.claims[1]])
    deps = make_deps(
        retriever, FakeLLM([bad, bad, bad]), FakeLLM([supported(1)] * 3), verify_log_path=log
    )

    report = run_analysis(deps, TEXT)

    rows = read_log(log)
    d5 = [i for r in rows if r["event"] == "verify" for i in r["issues"] if i["code"] == "D5"]
    assert d5 and d5[0]["claim_text"] == "페녹시에탄올은 안전합니다."
    assert [r["will_retry"] for r in rows if r["event"] == "verify"] == [True, True, False]
    assert any("고정 문장" in n for n in rows[-1]["notes"])
    assert any(c.origin == "fixed" for c in report.claims)


def test_no_log_file_when_no_path_is_given(retriever: Retriever, tmp_path: Path) -> None:
    run_analysis(make_deps(retriever, FakeLLM([GOOD]), FakeLLM([supported(0, 1)])), TEXT)

    assert list(tmp_path.glob("*.jsonl")) == []


def test_draft_prompt_is_v3_and_limits_connection_explanations() -> None:
    from flipfact.agent.draft import DRAFT_PROMPT
    from flipfact.agent.prompts import load_prompt

    prompt = load_prompt(DRAFT_PROMPT)

    assert DRAFT_PROMPT == "draft_report_v3"
    assert "이름이 별표 항목 이름과 일치" in prompt and "이유를 쓰지 않는다" in prompt
    assert "CAS 번호나 이명" in prompt
    assert "일본어" in prompt  # 언어 혼입 금지(D9와 함께)


# --- verify 로그 v2: 시도별 초안 전체, judge 판정 전부, 근거 스냅샷 (Phase 05 W0) -----------------


def test_log_keeps_every_claim_of_every_attempt(retriever: Retriever, tmp_path: Path) -> None:
    """실패한 문장만이 아니라 시도마다 초안 전체가 남아야 시도 N과 N+1을 나란히 볼 수 있다."""
    log = tmp_path / "verify.jsonl"
    incomplete = DraftOutput(claims=[GOOD.claims[0]])  # R2 누락 (D3)
    deps = make_deps(
        retriever, FakeLLM([incomplete, GOOD]), FakeLLM([supported(0, 1)]), verify_log_path=log
    )

    run_analysis(deps, TEXT, run_id="run-1")

    first, second = [r for r in read_log(log) if r["event"] == "verify"]
    assert first["log_version"] == 2
    assert [c["text"] for c in first["claims"]] == [GOOD.claims[0].text]
    assert [c["text"] for c in second["claims"]] == [c.text for c in GOOD.claims]
    one = second["claims"][0]
    assert one == {
        "index": 0,
        "text": GOOD.claims[0].text,
        "polarity": "caution",
        "source_ids": ["R1", "K1"],
        "origin": "llm",
    }


def test_log_keeps_all_judge_verdicts_not_only_failures(
    retriever: Retriever, tmp_path: Path
) -> None:
    """judge-사람 비교와 일관성 측정에는 '맞다'고 판정한 문장도 필요하다."""
    log = tmp_path / "verify.jsonl"
    mixed = JudgeOutput(
        verdicts=[
            Verdict(index=0, supported=True, reason="일치"),
            Verdict(index=1, supported=False, reason="근거에 없는 사실"),
        ]
    )
    deps = make_deps(
        retriever, FakeLLM([GOOD, GOOD]), FakeLLM([mixed, supported(0, 1)]), verify_log_path=log
    )

    run_analysis(deps, TEXT)

    first, second = [r for r in read_log(log) if r["event"] == "verify"]
    assert first["judged_indices"] == [0, 1]
    assert first["verdicts"] == [
        {"index": 0, "supported": True, "reason": "일치"},
        {"index": 1, "supported": False, "reason": "근거에 없는 사실"},
    ]
    assert [v["supported"] for v in second["verdicts"]] == [True, True]


def test_log_has_no_verdicts_when_the_judge_did_not_run(
    retriever: Retriever, tmp_path: Path
) -> None:
    log = tmp_path / "verify.jsonl"
    incomplete = DraftOutput(claims=[GOOD.claims[0]])
    deps = make_deps(
        retriever, FakeLLM([incomplete, GOOD]), FakeLLM([supported(0, 1)]), verify_log_path=log
    )

    run_analysis(deps, TEXT)

    first = [r for r in read_log(log) if r["event"] == "verify"][0]
    assert first["llm_check_ran"] is False
    assert first["judged_indices"] == [] and first["verdicts"] == []


def test_missing_verdict_is_logged_as_unjudged_not_as_supported(
    retriever: Retriever, tmp_path: Path
) -> None:
    log = tmp_path / "verify.jsonl"
    partial = JudgeOutput(verdicts=[Verdict(index=0, supported=True, reason="ok")])
    deps = make_deps(
        retriever, FakeLLM([GOOD, GOOD]), FakeLLM([partial, supported(0, 1)]), verify_log_path=log
    )

    run_analysis(deps, TEXT)

    first = [r for r in read_log(log) if r["event"] == "verify"][0]
    assert first["judged_indices"] == [0, 1]
    assert first["verdicts"][1] == {"index": 1, "supported": None, "reason": None}
    assert first["issue_codes"] == ["L1"]


def test_log_snapshots_the_evidence_once_before_the_first_draft(
    retriever: Retriever, tmp_path: Path
) -> None:
    """judge가 본 근거 문장을 나중에 그대로 다시 볼 수 있어야 한다(데이터가 바뀔 수 있다)."""
    log = tmp_path / "verify.jsonl"
    incomplete = DraftOutput(claims=[GOOD.claims[0]])
    deps = make_deps(
        retriever, FakeLLM([incomplete, GOOD]), FakeLLM([supported(0, 1)]), verify_log_path=log
    )

    run_analysis(deps, TEXT, run_id="run-1")

    rows = read_log(log)
    assert [r["event"] for r in rows] == ["draft_start", "verify", "verify", "finalize"]
    start = rows[0]
    assert start["run_id"] == "run-1" and start["log_version"] == 2
    by_id = {e["id"]: e for e in start["evidence"]}
    assert set(by_id) == {"R1", "K1", "R2"}
    assert by_id["R1"]["source_type"] == "regulation"
    assert by_id["R1"]["confidence"] == "confirmed"
    assert by_id["K1"]["confidence"] is None
    assert "1.0%" in by_id["R1"]["text"]
    assert by_id["R1"]["source_ref"] == "고시 별표 2 #1"


def test_finalize_log_keeps_the_final_claims_with_origin(
    retriever: Retriever, tmp_path: Path
) -> None:
    log = tmp_path / "verify.jsonl"
    bad = DraftOutput(claims=[claim("페녹시에탄올은 안전합니다.", ["R1"]), GOOD.claims[1]])
    deps = make_deps(
        retriever, FakeLLM([bad, bad, bad]), FakeLLM([supported(1)] * 3), verify_log_path=log
    )

    report = run_analysis(deps, TEXT)

    final = [r for r in read_log(log) if r["event"] == "finalize"][0]
    assert [c["text"] for c in final["final_claims"]] == [c.text for c in report.claims]
    assert [c["origin"] for c in final["final_claims"]] == [c.origin for c in report.claims]
    assert "fixed" in {c["origin"] for c in final["final_claims"]}


# --- 이미지 입력 (Phase 06 U11) ------------------------------------------------


class FakeOcr(OcrEngine):
    """준비한 글을 돌려주거나, 주어진 오류를 낸다."""

    name = "fake-ocr"

    def __init__(self, text: str = "", error: Exception | None = None) -> None:
        self._text, self._error = text, error
        self.reads = 0

    def read(self, image: Image.Image) -> OcrOutput:
        self.reads += 1
        if self._error:
            raise self._error
        return OcrOutput(text=self._text, latency_seconds=0.0)


PHOTO = Image.new("RGB", (40, 30), "white")


def test_image_input_is_read_by_ocr_and_goes_through_the_same_steps(retriever: Retriever) -> None:
    ocr = FakeOcr("전성분: 정제수, 페녹시에탄올, 메탄올")
    llm, judge = FakeLLM([GOOD]), FakeLLM([supported(0, 1)])

    report = run_analysis(make_deps(retriever, llm, judge, ocr=ocr), None, image=PHOTO)

    assert ocr.reads == 1
    assert {e.id for e in report.evidence} == {"R1", "K1", "R2"}
    assert report.uncertainty_notes == []


def test_explanations_in_the_ocr_text_are_not_treated_as_ingredients(retriever: Retriever) -> None:
    ocr = FakeOcr("전성분: 정제수, 페녹시에탄올, [판독 불가], 다시 찍어 주세요")
    only_phenoxy = DraftOutput(
        claims=[claim("페녹시에탄올은 별표 2 제한 항목이며 사용한도는 1.0%이다.", ["R1", "K1"])]
    )
    llm, judge = FakeLLM([only_phenoxy]), FakeLLM([supported(0)])

    report = run_analysis(make_deps(retriever, llm, judge, ocr=ocr), None, image=PHOTO)

    assert [t.text for t in report.analysis.tokens] == ["정제수", "페녹시에탄올"]
    assert any("읽지 못한" in n and "2" in n for n in report.uncertainty_notes)


def test_unreadable_photo_ends_without_ingredients_and_without_llm(retriever: Retriever) -> None:
    ocr = FakeOcr("사진이 흐려서 옮길 수 없습니다. 다시 찍어 주세요.")
    llm = FakeLLM([])

    report = run_analysis(make_deps(retriever, llm, ocr=ocr), None, image=PHOTO)

    assert report.analysis.tokens == []
    assert llm.calls == []
    assert any("성분표를 읽지 못했다" in n for n in report.uncertainty_notes)


def test_ocr_that_hit_the_output_limit_is_reported_not_raised(retriever: Retriever) -> None:
    ocr = FakeOcr(error=LLMTruncatedError("출력 상한"))
    llm = FakeLLM([])

    report = run_analysis(make_deps(retriever, llm, ocr=ocr), None, image=PHOTO)

    assert report.analysis.tokens == []
    assert llm.calls == []
    assert any(
        "사진을 읽는 중 실패" in n and "LLMTruncatedError" in n for n in report.uncertainty_notes
    )


def test_image_without_an_ocr_engine_is_refused_clearly(retriever: Retriever) -> None:
    with pytest.raises(ValueError, match="OCR"):
        run_analysis(make_deps(retriever, FakeLLM([])), None, image=PHOTO)


def test_text_and_image_together_are_refused(retriever: Retriever) -> None:
    deps = make_deps(retriever, FakeLLM([]), ocr=FakeOcr("정제수"))

    with pytest.raises(ValueError, match="하나만"):
        run_analysis(deps, TEXT, image=PHOTO)


def test_text_input_never_calls_ocr(retriever: Retriever) -> None:
    ocr = FakeOcr("정제수")

    run_analysis(make_deps(retriever, FakeLLM([GOOD]), FakeLLM([supported(0, 1)]), ocr=ocr), TEXT)

    assert ocr.reads == 0


def test_medical_sentences_are_counted_but_not_shown(retriever: Retriever) -> None:
    bad = DraftOutput(
        claims=[
            *GOOD.claims,
            claim("페녹시에탄올은 아토피를 일으킨다.", ["R1"]),  # D7
            claim("메탄올을 바르면 두드러기가 난다.", ["R9"]),  # D7 + D2: 내용은 숨긴다
            claim("메탄올은 흔히 용제로 쓰인다.", ["R9"]),  # D2: 지금처럼 보인다
        ]
    )
    llm = FakeLLM([bad, bad, bad])
    judge = FakeLLM([supported(0, 1)])

    report = run_analysis(make_deps(retriever, llm, judge, max_retries=2), TEXT)

    notes = "\n".join(report.uncertainty_notes)
    assert "의료 관련 문장 2개를 제외했습니다" in report.uncertainty_notes
    assert "아토피" not in notes and "두드러기" not in notes
    assert "흔히 용제로" in notes
