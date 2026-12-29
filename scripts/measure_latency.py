# ruff: noqa: E501
"""지연·비용 측정 (ADR-054). dev 평가 케이스만 쓴다. 기본은 dry-run(호출 없음).

    uv run python scripts/measure_latency.py                                  # 비용 추정
    uv run python scripts/measure_latency.py --mode deterministic --run       # AI 없이, 비용 0
    uv run python scripts/measure_latency.py --mode full --run --max-cost-usd 0.15   # 유료

결과: 요청별 원장은 data/eval/results/latency/(gitignore), 요약은 data/eval/latency_<모드>.json(커밋).
`--trace`는 LangSmith로 노드·LLM span의 이름과 시간만 보낸다(입출력·오류 문구는 가린다).
트레이싱 부담이 지연에 섞이므로 `--trace` 실행은 요약을 저장하지 않는다.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from flipfact import config
from flipfact.agent.factory import build_agent_deps
from flipfact.clients.llm_factory import build_real_llm
from flipfact.clients.tracing import TracedLLM, local_tracing
from flipfact.eval.latency_run import Measurement, measure
from flipfact.eval.report_cases import load_report_cases
from flipfact.eval.report_run import estimate_cases
from flipfact.observability.metrics import format_report, summarize
from flipfact.observability.tracing import force_tracing_off
from flipfact.service.factory import make_service_factory

SPLIT = "dev"  # test는 쓰지 않는다(ADR-054)
RESULTS_DIR = Path("data/eval/results/latency")
SUMMARY_DIR = Path("data/eval")


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def _base_deps():  # type: ignore[no-untyped-def]
    return build_agent_deps(None, None)


def _llm(model: str, max_output_tokens: int, node: str):  # type: ignore[no-untyped-def]
    return lambda: TracedLLM(build_real_llm(model, max_output_tokens=max_output_tokens), node)


def _builders() -> dict:
    settings = config.get_settings()
    return {
        "llm_builder": _llm(settings.llm_model, config.DRAFT_MAX_OUTPUT_TOKENS, "draft_report"),
        "judge_builder": _llm(settings.llm_judge_model, config.VERIFY_MAX_OUTPUT_TOKENS, "verify"),
    }


def run(args: argparse.Namespace) -> Measurement | None:
    force_tracing_off()  # 켜는 것은 아래 local_tracing 하나뿐이다
    settings = config.get_settings()
    cases = load_report_cases(config.NORMALIZE_EVAL_DIR, SPLIT)
    base = _base_deps()
    if args.mode == "full":
        estimate = estimate_cases(
            base, cases, draft_model=settings.llm_model, judge_model=settings.llm_judge_model
        )
        print(
            f"{SPLIT} {estimate.cases}건 중 LLM 호출 {estimate.llm_cases}건 × {args.repeats}회. "
            f"추정 ${estimate.typical_usd * args.repeats:.4f}, 최악 ${estimate.worst_usd * args.repeats:.4f}"
        )
    if not args.run:
        print(f"[dry-run] {args.mode} {len(cases)}건 × {args.repeats}회. 호출하지 않았다.")
        return None
    if args.mode == "full" and not args.max_cost_usd:
        raise SystemExit("유료 실행은 --max-cost-usd가 필요하다")
    if _git("status", "--porcelain", "--", "src", "scripts", f"data/eval/{SPLIT}"):
        raise SystemExit("커밋하지 않은 변경이 있다. 어떤 버전을 쟀는지 남도록 먼저 커밋한다")
    commit = _git("rev-parse", "--short", "HEAD")
    factory = make_service_factory(base, **(_builders() if args.mode == "full" else {}))
    key = settings.langsmith_api_key if args.trace else None
    if args.trace and key is None:
        raise SystemExit("--trace에는 .env의 LANGSMITH_API_KEY가 필요하다")
    with local_tracing(key, settings.langsmith_endpoint):
        result = measure(
            factory,
            cases[: args.limit],
            mode=args.mode,
            repeats=args.repeats,
            cap_usd=args.max_cost_usd or 0.0,
        )
    _save(args, result, commit, len(cases[: args.limit]))
    return result


def _save(args: argparse.Namespace, result: Measurement, commit: str, cases: int) -> None:
    run_id = datetime.now().strftime(f"latency-{args.mode}-%Y%m%d-%H%M%S")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    rows = RESULTS_DIR / f"{run_id}.jsonl"
    rows.write_text(
        "".join(e.model_dump_json() + "\n" for e in result.entries),
        encoding="utf-8",
        newline="\n",
    )
    summary = summarize(result.entries)
    if not args.trace:
        saved = {
            "run_id": run_id,
            "commit": commit,
            "mode": args.mode,
            "split": SPLIT,
            "cases": cases,
            "repeats": args.repeats,
            "model": config.get_settings().llm_model if args.mode == "full" else None,
            "machine": f"{platform.system()} {platform.machine()}, CPU {os.cpu_count()}",
            "spent_usd": round(result.spent_usd, 6),
            "stopped": result.stopped,
            "summary": summary.model_dump(),
        }
        (SUMMARY_DIR / f"latency_{args.mode}.json").write_text(
            json.dumps(saved, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    print(format_report(summary))
    print(f"\n비용 ${result.spent_usd:.4f}, 중단: {result.stopped or '없음'}, 원장 {rows}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("full", "deterministic"), default="full")
    parser.add_argument("--repeats", type=int, default=config.LATENCY_REPEATS)
    parser.add_argument("--limit", type=int, help="앞에서 N건만 (트레이스 확인용)")
    parser.add_argument("--run", action="store_true", help="실제로 돌린다 (full은 유료)")
    parser.add_argument("--max-cost-usd", type=float)
    parser.add_argument("--trace", action="store_true", help="LangSmith로 span을 보낸다")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
