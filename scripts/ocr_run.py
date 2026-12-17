# ruff: noqa: E501
"""OCR 후보 실행 (Phase 06 U9·U10). a 계열은 로컬, b·c 계열은 유료 API다.

uv run python scripts/ocr_run.py run --conditions a a-nocls                    # 로컬, 무료
uv run python scripts/ocr_run.py dry-run --conditions b b-original              # 비용 추정
uv run python scripts/ocr_run.py run --conditions b b-original --max-cost 0.2   # 승인 뒤
uv run python scripts/ocr_run.py run --conditions c --base a --max-cost 0.1
uv run python scripts/ocr_run.py table --images a b                            # dev 장별 F1
채점 요약은 `python -m flipfact.eval.run --suite ocr`.
"""

import argparse
import time
from functools import lru_cache

from flipfact import config
from flipfact.agent.prompts import load_prompt
from flipfact.clients.llm import AnthropicLLM, estimate_tokens
from flipfact.clients.ocr_llm import PostprocessOcrEngine, VisionOcrEngine
from flipfact.clients.ocr_rapidocr import RapidOcrEngine
from flipfact.clients.vision_llm import AnthropicVision, MeteredVision, anthropic_image_tokens
from flipfact.eval.normalize import build_matchers, configure_utf8_output
from flipfact.eval.ocr_cost import StageEstimate, estimate_text_stage, estimate_vision_stage
from flipfact.eval.ocr_data import (
    append_prediction,
    evaluate_conditions,
    image_paths,
    load_gold,
    read_predictions,
    split_rows,
)
from flipfact.eval.ocr_metrics import canonical
from flipfact.eval.ocr_runs import (
    CONDITIONS,
    StoredOcr,
    fingerprint,
    prepare,
    reusable_key,
    run_condition,
)
from flipfact.eval.suites import NORMALIZE_STAGES
from flipfact.normalize.master import MasterTable
from flipfact.normalize.pipeline import NormalizationPipeline
from flipfact.observability.cost import BudgetGuard, CostMeter, MeteredLLM
from flipfact.ocr.preprocess import load_image

VISION_PROMPT = "ocr_transcribe_v1"
POSTPROCESS_PROMPT = "ocr_postprocess_v1"


def images_for(split: str):
    rows = split_rows(split)
    paths = image_paths(rows)
    return rows, [(r.image_id, lambda p=paths[r.image_id]: load_image(p)) for r in rows]


def base_predictions(split: str, base: str) -> dict:
    found = {p.image_id: p for p in read_predictions(split) if p.condition == base}
    if not found:
        raise SystemExit(f"후처리의 입력이 없다: {base}를 먼저 돌린다")
    return found


def same_engine(engine):
    return lambda _: engine


def postprocessing(stored: dict, llm, prompt: str):
    return lambda image_id: PostprocessOcrEngine(StoredOcr(stored[image_id]), llm, prompt)


def run(split: str, names: list[str], base: str | None, max_cost: float | None) -> None:
    conditions = [CONDITIONS[n] for n in names]
    paid = any(c.family != "a" for c in conditions)
    if paid and max_cost is None:
        raise SystemExit("b·c 계열은 유료다. 승인받은 상한을 --max-cost로 준다.")
    if any(c.family == "c" for c in conditions) and not base:
        raise SystemExit("c는 --base <A 조건>이 필요하다.")
    meter = CostMeter(f"ocr-run-{time.strftime('%Y%m%d-%H%M%S')}", config.LLM_CALL_LOG_PATH)
    guard = BudgetGuard(max_cost or 0.0)
    api_key = config.get_settings().anthropic_api_key if paid else None
    rows, images = images_for(split)
    sources = {r.image_id: r.source for r in rows}

    def save(prediction) -> None:
        append_prediction(prediction, split, sources[prediction.image_id])
        note = f" (={prediction.reused_from})" if prediction.reused_from else ""
        error = f" 실패 {prediction.error}" if prediction.error else ""
        print(
            f"{prediction.condition} {prediction.image_id}: {prediction.latency_seconds:.1f}s ${prediction.cost_usd:.4f}{note}{error}",
            flush=True,
        )

    for condition in conditions:
        if condition.family == "a":
            engine_for = same_engine(RapidOcrEngine(use_cls=condition.use_cls))
        elif condition.family == "b":
            client = AnthropicVision(
                config.DEV_LLM_MODEL,
                api_key=api_key,
                max_output_tokens=config.OCR_MAX_OUTPUT_TOKENS,
            )
            metered = MeteredVision(client, meter, guard, node=f"ocr_{condition.name}")
            prompt = load_prompt(VISION_PROMPT)  # 크기는 prepare가 정했다(max_edge=None)
            engine_for = same_engine(VisionOcrEngine(metered, prompt, max_edge=None))
        else:
            llm = AnthropicLLM(
                config.DEV_LLM_MODEL,
                api_key=api_key,
                max_output_tokens=config.OCR_MAX_OUTPUT_TOKENS,
            )
            metered = MeteredLLM(llm, meter, guard, node="ocr_c")
            engine_for = postprocessing(
                base_predictions(split, base), metered, load_prompt(POSTPROCESS_PROMPT)
            )
        known = read_predictions(split)
        run_condition(
            condition, images, engine_for,
            existing=[p for p in known if p.condition == condition.name], reusable=known,
            save=save, spent=lambda: meter.total_usd, base=base if condition.family == "c" else None,
        )  # fmt: skip
    print(f"이번 실행의 LLM 비용 ${meter.total_usd:.4f}")


def estimate(split: str, names: list[str], base: str | None) -> list[StageEstimate]:
    _, images = images_for(split)
    known = read_predictions(split)
    planned = {reusable_key(p.condition, p.image_id, p.input_sha256) for p in known}
    output = {
        "typical_output_tokens": config.OCR_TYPICAL_OUTPUT_TOKENS,
        "max_output_tokens": config.OCR_MAX_OUTPUT_TOKENS,
    }
    stages = []
    for name in names:
        condition = CONDITIONS[name]
        done = {p.image_id for p in known if p.condition == name}
        if condition.family == "c":
            prompt_tokens = estimate_tokens(load_prompt(POSTPROCESS_PROMPT))
            texts = base_predictions(split, base).values() if base else []
            lengths = [estimate_tokens(p.text) for p in texts] or [config.OCR_TYPICAL_TEXT_TOKENS]
            stages.append(estimate_text_stage(
                name, config.DEV_LLM_MODEL, len(images) - len(done),
                typical_input_tokens=prompt_tokens + round(sum(lengths) / len(lengths)),
                worst_input_tokens=prompt_tokens + config.OCR_WORST_TEXT_TOKENS, **output,
            ))  # fmt: skip
        elif condition.family == "b":
            sizes = []
            for image_id, load in images:
                if image_id in done:
                    continue
                image = prepare(load(), condition)
                key = reusable_key(name, image_id, fingerprint(image))
                if key not in planned:
                    planned.add(key)
                    sizes.append(image.size)
            stages.append(estimate_vision_stage(
                name, config.DEV_LLM_MODEL, sizes, image_tokens=anthropic_image_tokens,
                prompt_tokens=estimate_tokens(load_prompt(VISION_PROMPT)), **output,
            ))  # fmt: skip
    return stages


def dry_run(split: str, names: list[str], base: str | None) -> None:
    total = [0.0, 0.0]
    print(f"{'조건':<14}{'호출':>5}{'입력 토큰':>12}{'보통 $':>10}{'최악 $':>10}")
    for e in estimate(split, names, base):
        total = [total[0] + e.typical_usd, total[1] + e.worst_usd]
        print(
            f"{e.stage:<14}{e.calls:>5}{e.input_tokens:>12,}{e.typical_usd:>10.4f}{e.worst_usd:>10.4f}"
        )
    print(
        f"합계: 보통 ${total[0]:.3f}, 최악 ${total[1]:.3f} ({config.DEV_LLM_MODEL}, 생각 토큰은 출력에 포함)"
    )


def table(per_image: list[str] | None) -> None:
    """dev 전용. test는 집계만 `--suite ocr`로 본다."""
    normalizer = NormalizationPipeline(build_matchers(NORMALIZE_STAGES, MasterTable()))
    canon = lru_cache(maxsize=None)(lambda name: canonical(name, normalizer))
    scored = evaluate_conditions(load_gold("dev"), read_predictions("dev"), canon)
    if per_image:
        scores = {n: {s.image_id: s for s in scored[n][1]} for n in per_image}
        print("| 이미지 | " + " | ".join(per_image) + " |")
        print("|---|" + "---|" * len(per_image))
        for image_id in next(iter(scores.values())):
            cells = [
                f"{s[image_id].f1:.2f}" + ("!" if s[image_id].fabricated else "")
                for s in scores.values()
            ]
            print(f"| {image_id} | " + " | ".join(cells) + " |")
        return
    names = list(scored)
    print("| 지표 | " + " | ".join(names) + " |")
    print("|---|" + "---|" * len(names))
    for key in next(iter(scored.values()))[0]:
        values = [scored[n][0][key] for n in names]
        print(f"| {key} | " + " | ".join("-" if v is None else f"{v:.4f}" for v in values) + " |")


def main() -> None:
    parser = argparse.ArgumentParser(description="OCR 후보 실행")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "dry-run"):
        p = sub.add_parser(command)
        p.add_argument("--conditions", nargs="+", required=True, choices=list(CONDITIONS))
        p.add_argument("--split", choices=["dev", "test"], default="dev")
        p.add_argument("--base", help="c가 글을 가져올 A 조건")
        p.add_argument("--max-cost", type=float)
        p.add_argument("--confirm-test", action="store_true")
    sub.add_parser("table").add_argument("--images", nargs="+")
    args = parser.parse_args()
    configure_utf8_output()
    if args.command == "table":
        table(args.images)
        return
    if args.split == "test" and not args.confirm_test:
        raise SystemExit("test는 최종 보고용이다. 정말 돌릴 때만 --confirm-test를 붙인다.")
    if args.command == "run":
        run(args.split, args.conditions, args.base, args.max_cost)
    else:
        dry_run(args.split, args.conditions, args.base)


if __name__ == "__main__":
    main()
