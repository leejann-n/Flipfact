"""라우터 세 안의 평가 (ADR-002). **기본은 dry-run이며 아무것도 보내지 않는다.**

사용:
  uv run python scripts/eval_router.py                    # 비용 dry-run + 규칙 안 dev
  uv run python scripts/eval_router.py --real --check     # 연결 확인 (유료, 승인 뒤)
  uv run python scripts/eval_router.py --real --arm single --round 0 --note "처음 작성"
  uv run python scripts/eval_router.py --real --arm all --split test --confirm-test
"""

import argparse
import json
import subprocess
import sys
from datetime import date, datetime

from flipfact import config
from flipfact.agent.factory import build_agent_deps
from flipfact.clients.llm import AnthropicLLM
from flipfact.eval.router_cases import load_cases
from flipfact.eval.router_estimate import EstimatorLLM, estimate_cost
from flipfact.eval.router_log import RunRow, check_allowed, dev_spent, read_rows, write_row
from flipfact.eval.router_run import (
    ARMS,
    Arm,
    FollowupCase,
    GuardCase,
    Result,
    Suites,
    Summary,
    build_router,
    load_jsonl,
    run_arm,
    summarize,
)
from flipfact.ingest.recalls import read_recalls
from flipfact.observability.cost import BudgetGuard, CostMeter, MeteredLLM, cost_usd
from flipfact.router.respond import Assistant
from flipfact.service.analysis import AnalysisService

LLM_ARMS: tuple[Arm, ...] = ("supervisor", "single")
RESULTS_DIR = config.ROUTER_RUNS_PATH.parent / "results" / "router"
CHECK_CASES = 2


def _suites(split: str) -> Suites:
    dev = split == "dev"
    return Suites(
        router=load_cases(config.ROUTER_DEV_PATH if dev else config.ROUTER_TEST_PATH),
        guard=load_jsonl(
            config.ROUTER_GUARD_DEV_PATH if dev else config.ROUTER_GUARD_TEST_PATH, GuardCase
        ),
        followup=load_jsonl(
            config.ROUTER_FOLLOWUP_DEV_PATH if dev else config.ROUTER_FOLLOWUP_TEST_PATH,
            FollowupCase,
        ),
    )


def _size(suites: Suites) -> int:
    return len(suites.router) + len(suites.guard) + sum(len(f.turns) for f in suites.followup)


def _assistant() -> Assistant:
    records, snapshot = read_recalls(config.RECALL_DB_PATH)
    service = AnalysisService(build_agent_deps(None, None))
    return Assistant(service, records, snapshot=snapshot, today=date.today)


def _print(arm: str, s: Summary) -> None:
    repeats = ", ".join(f"{a:.1%}" for a in s.accuracy_by_repeat)
    print(f"[{arm}] 정확도 {s.accuracy:.1%} (회별 {repeats})")
    print(
        f"  가드 통과 {s.guard_passed}/{s.guard_hits}, 가드 미탐 {s.guard_missed}/{s.guard_labeled}"
    )
    print(f"  후속 질문 {s.followup_correct}/{s.followup_total}, 오류 {s.errors}")
    print(
        f"  요청당 호출 {s.calls_per_request:.2f}, 토큰 {s.input_per_request:.0f}/"
        f"{s.output_per_request:.0f}, ${s.cost_per_request:.6f}, "
        f"지연 p50 {s.latency_p50:.2f}s p95 {s.latency_p95:.2f}s, 실행 비용 ${s.total_cost:.4f}"
    )
    for intent, row in s.confusion.items():
        print(f"  {intent}: {row}")


def dry_run() -> None:
    assistant, suites = _assistant(), _suites("dev")
    rules = summarize(
        run_arm(assistant, build_router("rules", None), CostMeter("dry"), suites, arm="rules")
    )
    print("== 규칙 안 (실제 실행, 비용 0, dev) ==")
    _print("rules", rules)

    gold = {c.text: c.intent for c in suites.router}
    test_ratio = _size(_suites("test")) / _size(suites)
    model, assumed = config.DEV_LLM_MODEL, config.ROUTER_ASSUMED_OUTPUT_TOKENS
    print(f"\n== LLM 안 dry-run ({model}, 보내는 것 없음) ==")
    print(f"dev 사례 {_size(suites)}개. 입력 토큰은 보수적으로 센 추정, 출력은 가정 {assumed}")
    dev_totals = [0.0] * len(assumed)
    for arm in LLM_ARMS:
        meter = CostMeter("dry")
        llm = MeteredLLM(EstimatorLLM(gold, output_tokens=assumed[0]), meter, BudgetGuard(1e9))
        results = run_arm(assistant, build_router(arm, llm), meter, suites, arm=arm)
        calls, tokens = len(meter.records), meter.total_tokens[0]
        used = [(r.input_tokens, r.output_tokens) for r in meter.records]
        costs = [estimate_cost(model, used, output_tokens=out) for out in assumed]
        dev_totals = [a + b for a, b in zip(dev_totals, costs, strict=True)]
        routed = [r for r in results if r.suite == "router"]
        print(
            f"  {arm}: 호출 {calls}, 입력 {tokens:,} 토큰, "
            f"요청당 입력 {sum(r.input_tokens for r in routed) / len(routed):.0f}, "
            f"dev 1회 " + " / ".join(f"${c:.3f}" for c in costs)
        )
    runs = config.ROUTER_MAX_TUNING_ROUNDS + 1
    print(f"\n== 합계 (출력 {assumed[0]} / {assumed[1]} 토큰) ==")
    for label, factor, cap in (
        (f"dev: 두 안 × {runs}회(0~3회차)", runs, config.ROUTER_DEV_MAX_USD),
        (
            f"test: 두 안 × {config.ROUTER_TEST_REPEATS}회",
            test_ratio * config.ROUTER_TEST_REPEATS,
            config.ROUTER_TEST_MAX_USD,
        ),
    ):
        print(
            f"{label}: "
            + " / ".join(f"${t * factor:.3f}" for t in dev_totals)
            + f", 상한 ${cap:.2f}"
        )
    per_call = [cost_usd(model, 2000, out) for out in (*assumed, 4096)]
    print(
        f"연결 확인(안마다 {CHECK_CASES}문장, 호출 최대 6번): "
        f"${6 * per_call[0]:.4f} / ${6 * per_call[1]:.4f} / 최악 ${6 * per_call[2]:.4f}, "
        f"상한 ${config.ROUTER_CHECK_MAX_USD:.2f}"
    )
    print(f"지금까지 dev에 쓴 돈: ${dev_spent(read_rows(config.ROUTER_RUNS_PATH)):.4f}")


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def _real_llm() -> AnthropicLLM:
    key = config.Settings().anthropic_api_key
    return AnthropicLLM(config.DEV_LLM_MODEL, api_key=key)


def _dev_errors(results: list[Result], suites: Suites) -> None:
    """튜닝에 쓰는 라우터 dev 오답만 문장과 함께 보인다. test는 문장을 보이지 않는다."""
    for r in results:
        if r.suite == "router" and not r.correct:
            case = suites.router[int(r.case_id) - 1]
            print(f"  오답 {r.arm} {r.gold} -> {r.predicted}: {case.text[:120]}")


def run(args: argparse.Namespace) -> None:
    rows = read_rows(config.ROUTER_RUNS_PATH)
    kind = "test" if args.split == "test" else "check" if args.check else "tune"
    arms: tuple[Arm, ...] = ARMS if args.arm == "all" else (args.arm,)
    if args.check:
        arms = LLM_ARMS
    if kind == "test" and not (args.confirm_test and args.arm == "all"):
        raise SystemExit("test는 --arm all --confirm-test로 세 안을 한 번에 돌린다")
    if kind == "tune" and (args.arm == "all" or not args.note):
        raise SystemExit("튜닝 실행은 --arm 하나와 --round, --note가 필요하다")
    check_allowed(rows, kind=kind, arm=args.arm, round_=args.round)
    if kind != "check" and _git(
        "status", "--porcelain", "--", "src", "scripts", "data/eval/dev", "data/eval/test"
    ):
        raise SystemExit("커밋하지 않은 변경이 있다. 어떤 버전을 돌렸는지 남도록 먼저 커밋한다")

    cap = {
        "check": min(config.ROUTER_CHECK_MAX_USD, config.ROUTER_DEV_MAX_USD - dev_spent(rows)),
        "tune": config.ROUTER_DEV_MAX_USD - dev_spent(rows),
        "test": config.ROUTER_TEST_MAX_USD,
    }[kind]
    suites = _suites(args.split)
    if args.check:
        suites = Suites(router=suites.router[:CHECK_CASES], guard=[], followup=[])
    run_id = datetime.now().strftime("router-%Y%m%d-%H%M%S")
    meter = CostMeter(run_id, config.LLM_CALL_LOG_PATH)
    needs_llm = any(a in LLM_ARMS for a in arms)
    llm = MeteredLLM(_real_llm(), meter, BudgetGuard(cap)) if needs_llm else None
    assistant, commit = _assistant(), _git("rev-parse", "--short", "HEAD")

    results: list[Result] = []
    finished = False
    try:
        for arm in arms:
            repeats = config.ROUTER_TEST_REPEATS if kind == "test" and arm in LLM_ARMS else 1
            for repeat in range(repeats):
                router = build_router(arm, llm)
                run_arm(assistant, router, meter, suites, arm=arm, repeat=repeat, sink=results)
        finished = True
    finally:
        # 중간에 멈춰도 쓴 돈과 결과는 남긴다. 멈춘 튜닝은 회차로 치지 않는다
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        (RESULTS_DIR / f"{run_id}.jsonl").write_text(
            "".join(r.model_dump_json() + "\n" for r in results), encoding="utf-8", newline="\n"
        )
        routed = [r for r in results if r.suite == "router"]
        tuned = kind == "tune" and finished
        measured = summarize(results) if tuned else None
        write_row(
            config.ROUTER_RUNS_PATH,
            RunRow(
                time=datetime.now().isoformat(timespec="seconds"),
                run_id=run_id,
                commit=commit,
                kind="check" if kind == "tune" and not finished else kind,
                arm=args.arm,
                round=args.round if tuned else None,
                cost_usd=round(meter.total_usd, 6),
                correct=sum(r.correct for r in routed) if kind != "test" else None,
                total=len(routed) if kind != "test" else None,
                note=(args.note or "") + ("" if finished else " (중단)"),
                followup_correct=measured.followup_correct if measured else None,
                followup_total=measured.followup_total if measured else None,
                latency_p50=round(measured.latency_p50, 3) if measured else None,
                latency_p95=round(measured.latency_p95, 3) if measured else None,
                cost_per_request=round(measured.cost_per_request, 7) if measured else None,
            ),
        )
        print(f"비용 ${meter.total_usd:.4f}, 결과 {RESULTS_DIR / f'{run_id}.jsonl'}")

    summaries = {arm: summarize([r for r in results if r.arm == arm]) for arm in arms}
    if kind == "test":
        saved = {"run_id": run_id, "commit": commit, "cost_usd": round(meter.total_usd, 6)}
        saved["arms"] = {arm: s.model_dump() for arm, s in summaries.items()}
        config.ROUTER_TEST_SUMMARY_PATH.write_text(
            json.dumps(saved, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    for arm, summary in summaries.items():
        _print(arm, summary)
    if kind != "test":
        _dev_errors(results, suites)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real", action="store_true", help="실제 API를 부른다(유료)")
    parser.add_argument("--arm", choices=(*ARMS, "all"), default="all")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--check", action="store_true", help="LLM 두 안의 연결 확인")
    parser.add_argument("--round", type=int)
    parser.add_argument("--note", help="이번 튜닝 회차에 바꾼 것")
    parser.add_argument("--confirm-test", action="store_true")
    args = parser.parse_args()
    # 규칙 안의 튜닝 회차는 비용이 없어 --real 없이 기록한다
    free_rules = args.arm == "rules" and args.round is not None
    if args.real or free_rules:
        run(args)
    else:
        dry_run()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    main()
