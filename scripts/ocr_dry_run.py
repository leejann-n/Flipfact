"""OCR 실험의 단계별 LLM 비용 추정 (Phase 06). 실제 호출은 하지 않는다.

uv run python scripts/ocr_dry_run.py [--openai-model gpt-6.2-sol]
"""

import argparse
from pathlib import Path

from flipfact import config
from flipfact.agent.prompts import load_prompt
from flipfact.clients.llm import estimate_tokens
from flipfact.clients.vision_llm import anthropic_image_tokens, openai_image_tokens
from flipfact.eval.ocr_cost import StageEstimate, estimate_text_stage, estimate_vision_stage
from flipfact.ingest.ocr_manifest import read_image_manifest
from flipfact.ingest.ocr_split import read_split

EVAL_DIR = Path("data/eval")


def estimates(openai_model: str) -> list[StageEstimate]:
    rows = {r.image_id: r for r in read_image_manifest(config.OCR_IMAGES_MANIFEST_PATH)}
    splits = {s: [rows[i] for i in read_split(EVAL_DIR, s)] for s in ("dev", "test")}
    prompt_tokens = estimate_tokens(load_prompt("ocr_transcribe_v1"))
    post_tokens = estimate_tokens(load_prompt("ocr_postprocess_v1"))
    output = {
        "typical_output_tokens": config.OCR_TYPICAL_OUTPUT_TOKENS,
        "max_output_tokens": config.OCR_MAX_OUTPUT_TOKENS,
    }
    real = [(r.width, r.height) for r in rows.values() if r.source == "real"]
    result = [
        estimate_vision_stage(
            "정답 초안(실제 사진)", model, real,
            image_tokens=tokens, prompt_tokens=prompt_tokens, **output,
        )
        for model, tokens in (
            (config.OCR_GOLD_ANTHROPIC_MODEL, anthropic_image_tokens),
            (openai_model, openai_image_tokens),
        )
    ]  # fmt: skip
    for split, images in splits.items():
        sizes = [(r.width, r.height) for r in images]
        result.append(
            estimate_vision_stage(
                f"{split} 후보 B",
                config.DEV_LLM_MODEL,
                sizes,
                image_tokens=anthropic_image_tokens,
                prompt_tokens=prompt_tokens,
                **output,
            )  # fmt: skip
        )
        result.append(
            estimate_text_stage(
                f"{split} 후보 C",
                config.DEV_LLM_MODEL,
                len(images),
                typical_input_tokens=post_tokens + config.OCR_TYPICAL_TEXT_TOKENS,
                worst_input_tokens=post_tokens + config.OCR_WORST_TEXT_TOKENS,
                **output,
            )  # fmt: skip
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="OCR 비용 dry-run")
    parser.add_argument("--openai-model", default=config.get_settings().openai_vision_model)
    total = [0.0, 0.0]
    print(f"{'단계':<20}{'모델':<20}{'호출':>5}{'입력 토큰':>12}{'보통 $':>10}{'최악 $':>10}")
    for e in estimates(parser.parse_args().openai_model):
        total = [total[0] + e.typical_usd, total[1] + e.worst_usd]
        print(
            f"{e.stage:<20}{e.model:<20}{e.calls:>5}{e.input_tokens:>12,}"
            f"{e.typical_usd:>10.3f}{e.worst_usd:>10.3f}"
        )
    print(f"합계: 보통 ${total[0]:.2f}, 최악 ${total[1]:.2f}")


if __name__ == "__main__":
    main()
