# ruff: noqa: E501  (한국어 설명 줄 길이)
"""report suite 러너 (ADR-025): 리포트 케이스를 에이전트에 넣고 실행 기록과 결정적 채점 결과를 남긴다.

    uv run python -m flipfact.eval.report_run --split dev --llm fake            # 비용 없이 배관 점검
    uv run python -m flipfact.eval.report_run --split dev --llm real --dry-run  # 호출 없이 비용 추정
    uv run python -m flipfact.eval.report_run --split dev --llm real --max-cost-usd 0.25   # 승인한 명령에서만

- 결과는 `data/eval/results/report/<split>/<시각>-<모델>/`에 쌓인다(gitignore): records.jsonl(케이스별 실행 기록),
  verify_log.jsonl(시도별 초안·judge 판정), llm_calls.jsonl, run_config.json, scores.json.
- `--llm real`은 `--max-cost-usd`를 직접 줘야 하고, dry-run 추정(일반)보다 작으면 거부한다. 예산 초과나 LLM
  실패가 나면 바로 멈추고(그 케이스는 기록하지 않는다), `--resume <폴더>`로 남은 케이스만 이어 돌린다.
- test는 `--confirm-test`와 깨끗한 작업 트리가 필요하고 한 번만 돌린다. 출력은 집계뿐이다.
"""

import argparse
import json
import re
import sys
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from flipfact import config
from flipfact.agent.draft import DRAFT_PROMPT, build_draft_messages
from flipfact.agent.evidence import build_evidence
from flipfact.agent.graph import AgentDeps, run_analysis
from flipfact.agent.guardrails import check_medical
from flipfact.agent.models import Claim, DraftClaim, DraftOutput, EvidenceItem
from flipfact.agent.tools import check_tokens, extract_tokens, normalize_tokens, retrieve_knowledge
from flipfact.agent.verify import VERIFY_PROMPT, JudgeOutput, Verdict
from flipfact.clients.llm import LLMClient, LLMMessage, LLMUsage, estimate_tokens
from flipfact.eval.report_cases import ReportCase, load_report_cases
from flipfact.eval.report_score import CaseScore, RunRecord, score_case, summarize_scores
from flipfact.observability.cost import BudgetGuard, CostMeter, MeteredLLM, cost_usd

RECORDS_FILE = "records.jsonl"
_EVIDENCE_LINE = re.compile(r"^\[(\w+)\] \((?:규정|지식), 성분: [^)]*(?:\([^)]*\))?[^)]*\) (.*)$")
_JUDGE_LINE = re.compile(r"^문장 (\d+):", re.MULTILINE)


class EchoLLM(LLMClient):
    """비용 없는 배관 점검용 가짜 LLM. 초안은 근거 문장을 그대로 옮기고, 검증은 전부 통과시킨다."""

    max_output_tokens = config.DRAFT_MAX_OUTPUT_TOKENS

    def __init__(self, model: str = "fake") -> None:
        self.model = model
        self.calls = 0

    def complete(self, messages: Sequence[LLMMessage]) -> str:
        raise NotImplementedError("report 러너는 구조화 출력만 쓴다")

    def complete_structured(self, messages: Sequence[LLMMessage], schema: type):  # type: ignore[no-untyped-def]
        self.calls += 1
        body = messages[-1].content
        if schema is DraftOutput:
            claims = []
            for line in body.splitlines():
                if match := _EVIDENCE_LINE.match(line):
                    claims.append(
                        DraftClaim(
                            text=match.group(2), polarity="info", source_ids=[match.group(1)]
                        )
                    )
            result = DraftOutput(claims=claims)
        else:
            result = JudgeOutput(
                verdicts=[
                    Verdict(index=int(i), supported=True, reason="echo")
                    for i in _JUDGE_LINE.findall(body)
                ]
            )
        self.last_usage = LLMUsage(
            model=self.model,
            input_tokens=estimate_tokens("".join(m.content for m in messages)),
            output_tokens=estimate_tokens(result.model_dump_json()),
        )
        return result


class Estimate(BaseModel):
    cases: int
    llm_cases: int  # LLM을 부르는 케이스 (의료 가드·근거 없음 제외)
    draft_input_tokens: int
    typical_usd: float  # 케이스마다 초안 1회 + 검증 1회
    worst_usd: float  # 케이스마다 재시도를 다 쓰고 출력이 상한까지 나온 경우


def estimate_cases(
    deps: AgentDeps, cases: Sequence[ReportCase], *, draft_model: str, judge_model: str
) -> Estimate:
    """결정적 노드를 돌려 실제로 보낼 프롬프트 크기를 재고, 호출 없이 비용을 추정한다."""
    llm_cases = draft_tokens = 0
    typical = worst = 0.0
    attempts = 1 + deps.max_retries
    for case in cases:
        evidence = _evidence_of(deps, case.ingredients_text)
        if check_medical(case.question).medical or not evidence:
            continue
        llm_cases += 1
        draft_in = estimate_tokens(
            "".join(m.content for m in build_draft_messages(case.ingredients_text, evidence))
        )
        judge_in = estimate_tokens("".join(e.text for e in evidence)) * 2 + 1500
        draft_tokens += draft_in
        typical += cost_usd(draft_model, draft_in, config.TYPICAL_DRAFT_OUTPUT_TOKENS)
        typical += cost_usd(judge_model, judge_in, config.TYPICAL_VERIFY_OUTPUT_TOKENS)
        worst += attempts * (
            cost_usd(draft_model, draft_in, config.DRAFT_MAX_OUTPUT_TOKENS)
            + cost_usd(judge_model, judge_in, config.VERIFY_MAX_OUTPUT_TOKENS)
        )
    return Estimate(
        cases=len(cases),
        llm_cases=llm_cases,
        draft_input_tokens=draft_tokens,
        typical_usd=typical,
        worst_usd=worst,
    )


def _evidence_of(deps: AgentDeps, text: str) -> list[EvidenceItem]:
    tokens = extract_tokens(text)
    matches = normalize_tokens(tokens, deps.normalizer)
    analysis = check_tokens(tokens, matches, deps.checker)
    return build_evidence(retrieve_knowledge(analysis, deps.retriever))


def load_records(out_dir: Path) -> list[RunRecord]:
    path = out_dir / RECORDS_FILE
    if not path.exists():
        return []
    return [
        RunRecord.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def run_cases(
    deps: AgentDeps,
    cases: Sequence[ReportCase],
    out_dir: Path,
    *,
    meter: CostMeter | None = None,
) -> list[RunRecord]:
    """케이스를 차례로 실행해 `records.jsonl`에 덧붙인다. 이미 기록된 케이스는 다시 부르지 않는다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "verify_log.jsonl"
    deps = replace(deps, verify_log_path=log_path)
    done = {r.case_id for r in load_records(out_dir)}
    for case in cases:
        if case.id in done:
            continue
        before = meter.total_usd if meter else 0.0
        run_id = f"{case.id}-{uuid.uuid4().hex[:6]}"
        report = run_analysis(deps, case.ingredients_text, case.question, run_id=run_id)
        rows = _rows(log_path, run_id)
        failed = [n for n in report.uncertainty_notes if n.startswith("LLM 초안 작성에 실패")]
        judge_failed = any("L2" in r.get("issue_codes", []) for r in rows)
        if failed or judge_failed:
            reason = failed[0] if failed else "LLM 검사(L2)에 실패했다"
            raise RuntimeError(f"{case.id}에서 멈춘다(결과를 기록하지 않음): {reason}")
        record = RunRecord(
            case_id=case.id,
            guard_medical=report.guard.medical,
            analysis=report.analysis,
            evidence=report.evidence,
            attempts=[_claims(r) for r in rows if r["event"] == "verify"],
            final_claims=report.claims,
            cost_usd=(meter.total_usd - before) if meter else 0.0,
        )
        with (out_dir / RECORDS_FILE).open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(record.model_dump_json() + "\n")
    wanted = {c.id for c in cases}
    by_id = {r.case_id: r for r in load_records(out_dir) if r.case_id in wanted}
    return [by_id[c.id] for c in cases if c.id in by_id]


def _rows(log_path: Path, run_id: str) -> list[dict]:  # type: ignore[type-arg]
    if not log_path.exists():
        return []
    rows = (json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines())
    return [r for r in rows if r["run_id"] == run_id]


def _claims(row: dict) -> list[Claim]:  # type: ignore[type-arg]
    return [
        Claim(
            text=c["text"], polarity=c["polarity"], source_ids=c["source_ids"], origin=c["origin"]
        )
        for c in row["claims"]
    ]


def write_scores(
    out_dir: Path, cases: Sequence[ReportCase], records: Sequence[RunRecord]
) -> list[CaseScore]:
    by_id = {r.case_id: r for r in records}
    scores = [score_case(c, by_id[c.id]) for c in cases if c.id in by_id]
    payload = {"summary": summarize_scores(scores), "cases": [s.model_dump() for s in scores]}
    (out_dir / "scores.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return scores


def format_summary(split: str, scores: Sequence[CaseScore], *, detail: bool) -> str:
    """집계 표. `detail`은 dev 전용(케이스별 문제). test는 집계만 낸다(튜닝에 쓰지 않으려고)."""
    s = summarize_scores(scores)

    def rate(key: str) -> str:
        r = s[key]
        return "해당 없음" if r["rate"] is None else f"{r['rate']:.1%} ({r['hit']}/{r['total']})"  # type: ignore[index]

    by_confidence = ", ".join(
        f"{name} {v['hit']}/{v['total']}"
        for name, v in s["coverage_by_confidence"].items()  # type: ignore[union-attr]
    )
    lines = [
        f"report 평가 split={split}: 케이스 {s['cases']}건 (LLM 안 부름 {s['llm_skipped']}건), 시도 횟수 분포 {s['attempts']}",
        f"- 규정 근거 언급률 — 첫 초안 {rate('first_draft_coverage')} [{by_confidence}]",
        f"- 규정 근거 언급률 — 최종 LLM 문장 {rate('final_llm_coverage')}, 고정 문장 포함 {rate('final_report_coverage')} (보충 {s['fixed_claims']}문장)",
        f"- 첫 초안에서 D 위반이 있는 문장 {rate('first_draft_claim_violation')}, 코드별 {s['first_draft_codes']}",
        f"- 첫 초안 확인 필요 표현 누락 {rate('possible_without_hedge')}, '해당 가능성' 약화 번짐 {s['spill_over_claims']}문장, 거짓 규제 언급 {s['false_regulated_mentions']}문장",
        f"- 최종본 확인 필요 표현 누락 {rate('final_possible_without_hedge')}, 약화 번짐 {s['final_spill_over_claims']}문장",
        f"- 최종본 점검(남은 D 위반, 0이어야 한다): {s['final_audit_codes'] or '없음'}",
        f"- 의료 가드: {s['guard']}",
        f"- 추정 비용 ${s['cost_usd']:.4f} (API 토큰 수 × config 단가, 청구액이 아니다)",
        "- 문장은 같은 케이스 안에서 서로 독립이 아니다. 비율의 구간은 그만큼 넓게 읽어야 한다.",
    ]
    if detail:
        for score in scores:
            problems = []
            if score.first_draft_missing:
                problems.append(f"첫 초안 누락 {score.first_draft_missing}")
            if score.first_draft_codes:
                problems.append(f"D {score.first_draft_codes}")
            if score.guard_expected != score.guard_actual:
                problems.append(f"가드 선언 {score.guard_expected} 실제 {score.guard_actual}")
            if problems:
                lines.append(f"  {score.case_id} ({score.kind}): {'; '.join(problems)}")
    return "\n".join(lines)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="report suite 평가")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--llm", choices=["fake", "real"], default="fake")
    parser.add_argument("--model", default=None, help="기본은 설정(LLM_MODEL)")
    parser.add_argument("--judge-model", default=None, help="기본은 설정(LLM_JUDGE_MODEL)")
    parser.add_argument("--dry-run", action="store_true", help="API를 부르지 않고 비용만 추정한다")
    parser.add_argument("--max-cost-usd", type=float, default=None)
    parser.add_argument("--confirm-large-model", action="store_true")
    parser.add_argument("--confirm-test", action="store_true")
    parser.add_argument("--allow-rerun", action="store_true")
    parser.add_argument("--resume", type=Path, default=None, help="이어 돌릴 결과 폴더")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    from flipfact.agent.factory import build_agent_deps
    from flipfact.clients.llm_factory import build_real_llm
    from flipfact.config import get_settings
    from flipfact.eval.normalize import (
        configure_utf8_output,
        current_commit,
        guard_test_run,
        record_test_run,
        require_clean_worktree,
    )

    args = _parse_args(sys.argv[1:] if argv is None else argv)
    configure_utf8_output()
    settings = get_settings()
    model = args.model or settings.llm_model
    judge_model = args.judge_model or settings.llm_judge_model
    cases = load_report_cases(config.NORMALIZE_EVAL_DIR, args.split)
    estimate = None
    if args.llm == "real":
        estimate = estimate_cases(
            build_agent_deps(None, None), cases, draft_model=model, judge_model=judge_model
        )
        print(
            f"[추정] 모델 {model} / 검증 {judge_model}: 케이스 {estimate.cases}건 중 LLM 호출 {estimate.llm_cases}건, "
            f"일반 ${estimate.typical_usd:.4f}, 재시도·상한 출력 최악치 ${estimate.worst_usd:.4f} "
            f"(단가 출처 {config.LLM_PRICES_SOURCE}, 추정치)"
        )
        if args.dry_run:
            return
        if args.max_cost_usd is None or args.max_cost_usd < estimate.typical_usd:
            raise SystemExit(
                f"--max-cost-usd를 추정(${estimate.typical_usd:.4f}) 이상으로 직접 줘야 실제 호출을 한다."
            )
    elif args.dry_run:
        raise SystemExit("--dry-run은 --llm real과 함께 쓴다(fake는 비용이 없다).")

    real_test = args.split == "test" and args.llm == "real"
    if real_test:
        guard_test_run(
            config.REPORT_TEST_RUNS_PATH,
            args.confirm_test,
            args.allow_rerun or args.resume is not None,
            "report",
        )
        require_clean_worktree()
    elif args.split == "test" and not args.confirm_test:
        raise SystemExit(
            "test 케이스를 읽으려면 --confirm-test가 필요하다(가짜 실행도 결과를 보게 된다)."
        )

    label = model if args.llm == "real" else "fake"
    out_dir = args.resume or (
        config.EVAL_RESULTS_DIR / "report" / args.split / f"{datetime.now():%Y%m%d-%H%M%S}-{label}"
    )
    meter = None
    if args.llm == "real":
        meter = CostMeter(out_dir.name, out_dir / "llm_calls.jsonl")
        guard = BudgetGuard(args.max_cost_usd)
        llm, judge = (
            MeteredLLM(
                build_real_llm(
                    name, max_output_tokens=limit, confirm_large_model=args.confirm_large_model
                ),
                meter,
                guard,
                node,
            )
            for name, limit, node in [
                (model, config.DRAFT_MAX_OUTPUT_TOKENS, "draft_report"),
                (judge_model, config.VERIFY_MAX_OUTPUT_TOKENS, "verify"),
            ]
        )
    else:
        llm = judge = EchoLLM()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "run_config.json").write_text(
        json.dumps(
            {
                "split": args.split,
                "llm": args.llm,
                "model": label,
                "judge_model": judge_model if args.llm == "real" else "fake",
                "draft_prompt": DRAFT_PROMPT,
                "verify_prompt": VERIFY_PROMPT,
                "commit": current_commit(),
                "max_cost_usd": args.max_cost_usd,
                "estimate": estimate.model_dump() if estimate else None,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"결과 폴더: {out_dir}")
    records = run_cases(build_agent_deps(llm, judge), cases, out_dir, meter=meter)
    scores = write_scores(out_dir, cases, records)
    print(format_summary(args.split, scores, detail=args.split == "dev"))
    if meter and estimate and estimate.typical_usd:
        print(
            f"실제(추정 단가) ${meter.total_usd:.4f} / dry-run 일반 추정의 {meter.total_usd / estimate.typical_usd:.1f}배"
        )
    if real_test:
        record_test_run(
            config.REPORT_TEST_RUNS_PATH, "report", [model, DRAFT_PROMPT, VERIFY_PROMPT]
        )


if __name__ == "__main__":
    main()
