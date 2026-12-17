# ruff: noqa: E501  (한국어 설명 줄 길이)
"""judge 실행 CLI: 오류 주입 민감도와 판정 일관성 (ADR-023). 둘 다 사람 없이 잰다.

    uv run python -m flipfact.eval.judge_run injected --records <report dev 결과 폴더> --llm fake
    uv run python -m flipfact.eval.judge_run consistency --records <폴더> --llm real --dry-run
    uv run python -m flipfact.eval.judge_run consistency --records <폴더> --llm real --max-cost-usd 0.25  # 승인한 명령에서만

    uv run python -m flipfact.eval.judge_run reliability --llm real --dry-run   # 사람 채점이 끝난 뒤

- injected·consistency의 입력은 **dev** 실행 기록뿐이다. test 기록은 거부한다(judge 프롬프트 조정과 측정은 dev 문장으로만).
- reliability는 test 대기열의 사람 라벨과 judge 판정을 비교한다. 그 단계의 채점이 끝나기 전에는 judge를 부르지 않는다
  (채점하는 사람이 판정을 먼저 보지 않게).
- 호출 목록을 먼저 만들고 dry-run과 실행이 같은 목록을 쓴다.
"""

import argparse
import json
import random
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from pydantic import BaseModel

from flipfact import config
from flipfact.agent.prompts import load_prompt
from flipfact.agent.verify import VERIFY_PROMPT
from flipfact.clients.llm import LLMClient, estimate_tokens
from flipfact.eval.judge import (
    JUDGE_PROMPT,
    JUDGE_PROMPTS,
    InjectedPair,
    JudgePair,
    consistency_metrics,
    injected_pairs,
    judge_batch,
    natural_pairs,
    spill_pairs,
    summarize_injected,
)
from flipfact.eval.judge_sample import (
    Label,
    current_stage,
    next_item,
    read_labels,
    reliability_report,
)
from flipfact.eval.report_run import EchoLLM, load_records
from flipfact.observability.cost import BudgetGuard, CostMeter, MeteredLLM, cost_usd


@dataclass(frozen=True)
class Call:
    condition: str
    repeat: int
    pairs: tuple[JudgePair, ...]


class CallEstimate(BaseModel):
    calls: int
    typical_usd: float
    worst_usd: float


def injected_calls(pairs: Sequence[JudgePair]) -> list[Call]:
    """쌍 하나당 한 번. 다른 문장의 영향을 받지 않는 판정이다."""
    return [Call("single", 0, (p,)) for p in pairs]


def consistency_calls(
    pairs: Sequence[JudgePair], *, repeats: int, max_items: int, seed: int
) -> list[Call]:
    """세 조건의 호출 목록. same_batch: 케이스별 묶음을 그대로 반복, single: 문장 하나씩, shuffled_batch: 섞인 묶음."""
    rng = random.Random(seed)
    by_case: dict[str, list[JudgePair]] = {}
    for pair in pairs:
        by_case.setdefault(pair.case_id, []).append(pair)
    case_ids = sorted(by_case)
    rng.shuffle(case_ids)
    batches: list[list[JudgePair]] = []
    items: list[JudgePair] = []
    for case_id in case_ids:
        group = by_case[case_id][: max_items - len(items)]
        if not group:
            break
        batches.append(group)
        items += group
    calls: list[Call] = []
    for repeat in range(repeats):
        calls += [Call("same_batch", repeat, tuple(b)) for b in batches]
        calls += [Call("single", repeat, (p,)) for p in items]
        shuffled = list(items)
        rng.shuffle(shuffled)
        start = 0
        for batch in batches:  # 원래 묶음 크기대로, 구성만 섞는다
            calls.append(
                Call("shuffled_batch", repeat, tuple(shuffled[start : start + len(batch)]))
            )
            start += len(batch)
    return calls


def estimate_calls(calls: Sequence[Call], prompt: str, model: str) -> CallEstimate:
    system = estimate_tokens(load_prompt(prompt))
    typical = worst = 0.0
    for call in calls:
        body = sum(
            estimate_tokens(p.claim_text + "".join(e.text for e in p.evidence)) + 40
            for p in call.pairs
        )
        tokens = system + body
        typical += cost_usd(model, tokens, config.TYPICAL_VERDICT_OUTPUT_TOKENS * len(call.pairs))
        worst += cost_usd(model, tokens, config.VERIFY_MAX_OUTPUT_TOKENS)
    return CallEstimate(calls=len(calls), typical_usd=typical, worst_usd=worst)


def load_items(path: Path) -> list[InjectedPair]:
    """이전 injected 실행이 저장한 문장들. 검사 규칙이 바뀌어도 같은 집합을 다시 판정할 수 있다."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return [InjectedPair.model_validate(x) for x in data["items"]]


def run_calls(
    llm: LLMClient,
    calls: Sequence[Call],
    prompt: str,
    *,
    reasons: dict[str, str] | None = None,
) -> dict[tuple[str, int], dict[str, bool | None]]:
    results: dict[tuple[str, int], dict[str, bool | None]] = {}
    for call in calls:
        results.setdefault((call.condition, call.repeat), {}).update(
            judge_batch(llm, call.pairs, prompt, reasons=reasons)
        )
    return results


def ensure_labeling_done(queue: Sequence[JudgePair], labels: Sequence[Label]) -> None:
    valid = sum(x.label != "unsure" for x in labels)
    stage = current_stage(queue, labels)
    if next_item(queue, labels, stage=stage) is not None:
        raise SystemExit(
            f"{stage}단계 사람 채점이 끝나지 않았다(유효 {valid}건). 끝나기 전에는 judge를 부르지 않는다."
        )


def require_dev_records(records_dir: Path) -> None:
    path = records_dir / "run_config.json"
    if not path.exists() or json.loads(path.read_text(encoding="utf-8"))["split"] != "dev":
        raise SystemExit(
            f"dev 실행 기록만 쓸 수 있다(test 문장은 judge 조정·측정에 쓰지 않는다): {records_dir}"
        )


def _injected_report(
    injected: Sequence[InjectedPair], results: dict[tuple[str, int], dict[str, bool | None]]
) -> dict[str, object]:
    verdicts = results.get(("single", 0), {})
    return summarize_injected(injected, verdicts)


def _consistency_report(
    results: dict[tuple[str, int], dict[str, bool | None]],
) -> dict[str, object]:
    conditions = sorted({c for c, _ in results})
    return {
        condition: consistency_metrics(
            [results[key] for key in sorted(results) if key[0] == condition]
        )
        for condition in conditions
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="judge 민감도·일관성")
    parser.add_argument("mode", choices=["injected", "consistency", "reliability"])
    parser.add_argument(
        "--records",
        type=Path,
        default=None,
        help="report dev 실행 결과 폴더 (reliability는 불필요)",
    )
    parser.add_argument("--prompt", choices=[*JUDGE_PROMPTS, VERIFY_PROMPT], default=JUDGE_PROMPT)
    parser.add_argument(
        "--include-spill", action="store_true", help="injected: 첫 초안의 실제 약화 번짐 문장도"
    )
    parser.add_argument("--only", default=None, help="injected: 이 종류만 (예: real_spill)")
    parser.add_argument(
        "--pairs-from", type=Path, default=None, help="injected: 저장한 문장 다시 판정"
    )
    parser.add_argument("--llm", choices=["fake", "real"], default="fake")
    parser.add_argument("--model", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-cost-usd", type=float, default=None)
    parser.add_argument("--confirm-large-model", action="store_true")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    from flipfact.clients.llm_factory import build_real_llm
    from flipfact.config import get_settings
    from flipfact.eval.normalize import configure_utf8_output, current_commit

    configure_utf8_output()
    if args.mode == "reliability":
        if not config.JUDGE_SAMPLE_PATH.exists():
            raise SystemExit(
                "채점 대기열이 없다. 먼저 scripts/judge_label.py build를 실행하고 채점한다."
            )
        queue = [
            JudgePair.model_validate_json(x)
            for x in config.JUDGE_SAMPLE_PATH.read_text(encoding="utf-8").splitlines()
        ]
        labels = read_labels(config.JUDGE_LABELS_PATH)
        ensure_labeling_done(queue, labels)
        labeled = {x.pair_id for x in labels if x.label != "unsure"}
        calls = injected_calls([p for p in queue if p.pair_id in labeled])
    else:
        if args.records is None:
            raise SystemExit("--records가 필요하다")
        require_dev_records(args.records)
        records = load_records(args.records)
    if args.mode == "reliability":
        print(f"신뢰도: 사람 라벨 {len(calls)}건")
    elif args.mode == "injected":
        if args.pairs_from:
            injected = load_items(args.pairs_from)
        else:
            injected = injected_pairs(records, seed=config.JUDGE_SEED)
            injected += spill_pairs(records) if args.include_spill else []
        if args.only:
            injected = [i for i in injected if i.kind == args.only]
        calls = injected_calls([i.pair for i in injected])
        kinds = Counter(i.kind for i in injected)
        controls = sum(i.expected_supported for i in injected)
        print(
            f"오류 주입 {len(injected) - controls - kinds['real_spill']}건 + 대조군 {controls}건 "
            f"+ 실제 번짐 {kinds['real_spill']}건"
        )
    else:
        pairs = natural_pairs(records)
        calls = consistency_calls(
            pairs,
            repeats=config.JUDGE_CONSISTENCY_REPEATS,
            max_items=config.JUDGE_CONSISTENCY_MAX_ITEMS,
            seed=config.JUDGE_SEED,
        )
        print(
            f"일관성: 문장 {len({p.pair_id for c in calls for p in c.pairs})}개, 호출 {len(calls)}회"
        )
    model = args.model or get_settings().llm_judge_model
    meter = None
    if args.llm == "real":
        estimate = estimate_calls(calls, args.prompt, model)
        print(
            f"[추정] 모델 {model}, 프롬프트 {args.prompt}: 호출 {estimate.calls}회, 일반 ${estimate.typical_usd:.4f}, 출력 상한 최악치 ${estimate.worst_usd:.4f} (추정치)"
        )
        if args.dry_run:
            return
        if args.max_cost_usd is None or args.max_cost_usd < estimate.typical_usd:
            raise SystemExit(
                f"--max-cost-usd를 추정(${estimate.typical_usd:.4f}) 이상으로 직접 줘야 실제 호출을 한다."
            )
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        meter = CostMeter(stamp, config.EVAL_RESULTS_DIR / "judge" / f"{stamp}-calls.jsonl")
        llm: LLMClient = MeteredLLM(
            build_real_llm(
                model,
                max_output_tokens=config.VERIFY_MAX_OUTPUT_TOKENS,
                confirm_large_model=args.confirm_large_model,
            ),
            meter,
            BudgetGuard(args.max_cost_usd),
            "judge",
        )
    else:
        llm = EchoLLM()
    reasons: dict[str, str] = {}
    results = run_calls(llm, calls, args.prompt, reasons=reasons)
    if args.mode == "injected":
        report = _injected_report(injected, results)
    elif args.mode == "consistency":
        report = _consistency_report(results)
    else:
        report = reliability_report(queue, labels, results.get(("single", 0), {}))
    out = (
        config.EVAL_RESULTS_DIR
        / "judge"
        / f"{datetime.now():%Y%m%d-%H%M%S}-{args.mode}-{args.prompt}-{args.llm}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "mode": args.mode,
                "prompt": args.prompt,
                "model": model if args.llm == "real" else "fake",
                "records": str(args.records),
                "commit": current_commit(),
                "prompt_sha256": sha256(load_prompt(args.prompt).encode()).hexdigest(),
                "cost_usd": meter.total_usd if meter else 0.0,
                "report": report,
                "items": [
                    {
                        **i.model_dump(),
                        "supported": results.get(("single", 0), {}).get(i.pair.pair_id),
                        "reason": reasons.get(i.pair.pair_id, ""),
                    }
                    for i in (injected if args.mode == "injected" else [])
                ],
                "verdicts": [
                    {"condition": c, "repeat": r, "answers": a}
                    for (c, r), a in sorted(results.items())
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if meter:
        print(f"실제(추정 단가) ${meter.total_usd:.4f}")
    print(f"저장: {out}")


if __name__ == "__main__":
    main()
