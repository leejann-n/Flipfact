# ruff: noqa: E501  (한국어 설명 줄 길이)
"""분석 에이전트 CLI (Phase 04).

  LLM 없이(결정적 섹션만):   uv run python scripts/cli_agent.py "정제수, 페녹시에탄올"
  호출 없이 비용만 추정:      uv run python scripts/cli_agent.py "..." --llm real --dry-run
  실제 호출(승인한 명령에서만): uv run python scripts/cli_agent.py "..." --llm real --max-cost-usd 0.25

- `--llm real`일 때만 API를 부른다. 기본 모델은 설정(`config.DEV_LLM_MODEL`, `.env`로 덮어쓸 수 있음)이고,
  기본 모델이 아닌 모델은 `--confirm-large-model`이 있어야 한다. 호출마다 토큰·예상 비용을 기록하고, 한 번 실행의 비용이
  `--max-cost-usd`(기본 1달러)를 넘을 것 같으면 호출 전에 멈춘다. API 키는 출력하지 않는다.
- 호출 기록: data/processed/llm_calls.jsonl, 의료 가드 로그: data/processed/guard_log.jsonl,
  verify 문제 목록·재시도 사유: data/processed/verify_log.jsonl (모두 gitignore, run_id로 이어 볼 수 있다)
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

from flipfact import config
from flipfact.agent.draft import build_draft_messages
from flipfact.agent.evidence import build_evidence
from flipfact.agent.factory import build_agent_deps
from flipfact.agent.graph import run_analysis
from flipfact.agent.render import render_report
from flipfact.agent.tools import check_tokens, extract_tokens, normalize_tokens, retrieve_knowledge
from flipfact.clients.llm import LLMClient, estimate_tokens
from flipfact.clients.llm_factory import build_real_llm
from flipfact.config import get_settings
from flipfact.observability.cost import BudgetGuard, CostMeter, MeteredLLM, cost_usd

TYPICAL_DRAFT_OUTPUT_TOKENS = (
    1500  # 일반적인 초안 출력 크기(추정). 최악치는 max_output_tokens로 계산한다
)


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description="성분표 분석 에이전트")
    parser.add_argument("text", nargs="?", help="성분표 텍스트")
    parser.add_argument("--file", type=Path, help="성분표가 든 텍스트 파일")
    parser.add_argument("--question", help="추가 질문(의료 질문이면 고정 안내문으로 답한다)")
    parser.add_argument("--llm", choices=["none", "real"], default="none")
    parser.add_argument(
        "--model", default=None, help="기본은 설정(LLM_MODEL, 기본값 config.DEV_LLM_MODEL)"
    )
    parser.add_argument("--judge-model", default=None, help="기본은 설정(LLM_JUDGE_MODEL)")
    parser.add_argument("--confirm-large-model", action="store_true")
    parser.add_argument("--max-cost-usd", type=float, default=config.LLM_DEFAULT_MAX_COST_USD)
    parser.add_argument("--dry-run", action="store_true", help="API를 부르지 않고 비용만 추정한다")
    args = parser.parse_args(argv)
    text = args.file.read_text(encoding="utf-8") if args.file else args.text
    if not text:
        parser.error("성분표 텍스트나 --file이 필요하다")
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    settings = get_settings()
    args.model = args.model or settings.llm_model
    judge_model = args.judge_model or settings.llm_judge_model
    if args.llm == "real":
        _require_confirmed_models(parser, args, judge_model)

    meter = CostMeter(datetime.now().strftime("%Y%m%d-%H%M%S"), config.LLM_CALL_LOG_PATH)
    guard = BudgetGuard(args.max_cost_usd)
    llm = judge = None
    if args.llm == "real" and not args.dry_run:
        llm = _metered(
            build_real_llm(
                args.model,
                max_output_tokens=config.DRAFT_MAX_OUTPUT_TOKENS,
                confirm_large_model=args.confirm_large_model,
            ),
            meter,
            guard,
            "draft_report",
        )
        judge = _metered(
            build_real_llm(
                judge_model,
                max_output_tokens=config.VERIFY_MAX_OUTPUT_TOKENS,
                confirm_large_model=args.confirm_large_model,
            ),
            meter,
            guard,
            "verify",
        )
        print(
            f"[실제 호출] 모델 {args.model} / 검증 {judge_model} / 비용 상한 ${args.max_cost_usd:.2f}",
            file=sys.stderr,
        )
    deps = build_agent_deps(
        llm, judge, guard_log_path=config.GUARD_LOG_PATH, verify_log_path=config.VERIFY_LOG_PATH
    )
    if args.dry_run:
        _dry_run(deps, text, args, judge_model)
        return
    print(render_report(run_analysis(deps, text, args.question, run_id=meter.run_id)))
    if args.llm == "real":
        _print_cost(meter, args.max_cost_usd)


def _metered(llm: LLMClient, meter: CostMeter, guard: BudgetGuard, node: str) -> MeteredLLM:
    return MeteredLLM(llm, meter, guard, node)


def _require_confirmed_models(
    parser: argparse.ArgumentParser, args: argparse.Namespace, judge_model: str
) -> None:
    for model in {args.model, judge_model}:
        if model not in config.LLM_MODELS_WITHOUT_CONFIRMATION and not args.confirm_large_model:
            parser.error(
                f"모델 '{model}'은 기본 모델({config.DEV_LLM_MODEL})이 아니다. 큰 모델은 승인을 받은 뒤 "
                "--confirm-large-model과 함께 쓴다. (.env의 LLM_MODEL·LLM_JUDGE_MODEL 값이면 .env를 고친다)"
            )


def _dry_run(deps, text: str, args: argparse.Namespace, judge_model: str) -> None:  # type: ignore[no-untyped-def]
    """결정적 4노드를 돌려 실제로 보낼 프롬프트 크기를 재고, 호출 없이 비용을 추정한다."""
    tokens = extract_tokens(text)
    analysis = retrieve_knowledge(
        check_tokens(tokens, normalize_tokens(tokens, deps.normalizer), deps.checker),
        deps.retriever,
    )
    evidence = build_evidence(analysis)
    attempts = 1 + config.AGENT_MAX_RETRIES
    print(
        f"[dry-run] 근거 {len(evidence)}개 (규정 {sum(e.source_type == 'regulation' for e in evidence)}, 지식 {sum(e.source_type == 'knowledge' for e in evidence)}). API를 부르지 않는다."
    )
    if not evidence:
        print("[dry-run] 근거가 없어 LLM을 부르지 않는다. 예상 비용 $0.")
        return
    draft_in = estimate_tokens("".join(m.content for m in build_draft_messages(text, evidence)))
    judge_in = estimate_tokens("".join(e.text for e in evidence)) * 2 + 1500
    typical = cost_usd(args.model, draft_in, TYPICAL_DRAFT_OUTPUT_TOKENS) + cost_usd(
        judge_model, judge_in, 600
    )
    worst_one = cost_usd(args.model, draft_in, config.DRAFT_MAX_OUTPUT_TOKENS) + cost_usd(
        judge_model, judge_in, config.VERIFY_MAX_OUTPUT_TOKENS
    )
    print(f"[dry-run] 초안 입력 약 {draft_in}토큰(보수적 추정), 검증 입력 약 {judge_in}토큰")
    print(f"[dry-run] 모델 {args.model} / 검증 {judge_model}")
    print(f"[dry-run] 일반적인 1회(초안 1 + 검증 1) 예상 ${typical:.4f}")
    print(
        f"[dry-run] 재시도 포함 최악치(초안 {attempts}회) 상한 ${worst_one * attempts:.4f} / 실행 상한 ${args.max_cost_usd:.2f}"
    )
    print(
        "[dry-run] 단가 출처: " + config.LLM_PRICES_SOURCE + " (추정치, 실제 과금과 다를 수 있다)"
    )


def _print_cost(meter: CostMeter, cap: float) -> None:
    print("\n■ LLM 사용량 (추정 비용)", file=sys.stderr)
    for r in meter.records:
        print(
            f"  {r.node:<13} {r.model} 입력 {r.input_tokens} 출력 {r.output_tokens} → ${r.cost_usd:.5f}",
            file=sys.stderr,
        )
    tin, tout = meter.total_tokens
    print(
        f"  합계 입력 {tin} 출력 {tout} → ${meter.total_usd:.5f} (상한 ${cap:.2f}, 호출 {len(meter.records)}회)",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main(sys.argv[1:])
