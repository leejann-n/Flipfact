"""OCR 실험의 dry-run 비용 추정."""

import pytest

from flipfact.eval.ocr_cost import estimate_text_stage, estimate_vision_stage

HAIKU = "claude-haiku-5-5"  # 입력 $0.10, 출력 $0.50 / 1M


def test_vision_stage_prices_image_prompt_and_output_tokens() -> None:
    stage = estimate_vision_stage(
        "dev B",
        HAIKU,
        [(280, 280), (280, 280)],
        image_tokens=lambda w, h: (w // 28) * (h // 28),
        prompt_tokens=100,
        typical_output_tokens=500,
        max_output_tokens=1000,
    )

    assert (stage.calls, stage.input_tokens) == (2, 400)
    assert stage.typical_usd == pytest.approx((400 * 0.10 + 1000 * 0.50) / 1e6)
    assert stage.worst_usd == pytest.approx((400 * 0.10 + 2000 * 0.50) / 1e6)


def test_text_stage_uses_the_worst_case_input_length() -> None:
    stage = estimate_text_stage(
        "dev C",
        HAIKU,
        3,
        typical_input_tokens=1000,
        worst_input_tokens=4000,
        typical_output_tokens=500,
        max_output_tokens=1000,
    )

    assert stage.input_tokens == 3000
    assert stage.worst_usd == pytest.approx(3 * (4000 * 0.10 + 1000 * 0.50) / 1e6)
