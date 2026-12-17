"""OCR 실험의 dry-run 비용 추정. 실제 호출 없이 단가표와 이미지 크기로 계산한다."""

from collections.abc import Callable, Sequence

from pydantic import BaseModel

from flipfact.observability.cost import cost_usd


class StageEstimate(BaseModel):
    stage: str
    model: str
    calls: int
    input_tokens: int
    typical_usd: float
    worst_usd: float  # 출력이 상한까지 나온 경우


def estimate_vision_stage(
    stage: str,
    model: str,
    sizes: Sequence[tuple[int, int]],
    *,
    image_tokens: Callable[[int, int], int],
    prompt_tokens: int,
    typical_output_tokens: int,
    max_output_tokens: int,
) -> StageEstimate:
    inputs = [image_tokens(w, h) + prompt_tokens for w, h in sizes]
    return StageEstimate(
        stage=stage,
        model=model,
        calls=len(inputs),
        input_tokens=sum(inputs),
        typical_usd=sum(cost_usd(model, i, typical_output_tokens) for i in inputs),
        worst_usd=sum(cost_usd(model, i, max_output_tokens) for i in inputs),
    )


def estimate_text_stage(
    stage: str,
    model: str,
    calls: int,
    *,
    typical_input_tokens: int,
    worst_input_tokens: int,
    typical_output_tokens: int,
    max_output_tokens: int,
) -> StageEstimate:
    return StageEstimate(
        stage=stage,
        model=model,
        calls=calls,
        input_tokens=calls * typical_input_tokens,
        typical_usd=calls * cost_usd(model, typical_input_tokens, typical_output_tokens),
        worst_usd=calls * cost_usd(model, worst_input_tokens, max_output_tokens),
    )
