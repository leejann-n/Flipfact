# ruff: noqa: E501  (한국어 설명 줄 길이)
"""설정에서 실제 LLM 구현체를 만든다. 실제 호출을 하는 객체는 여기서만 만들어진다."""

from flipfact.clients.llm import AnthropicLLM, LLMClient
from flipfact.clients.vision_llm import AnthropicVision
from flipfact.config import Settings, get_settings


def build_real_llm(
    model: str,
    *,
    max_output_tokens: int,
    confirm_large_model: bool = False,
    settings: Settings | None = None,
) -> LLMClient:
    """`LLM_PROVIDER`에 맞는 실제 클라이언트. pytest 안에서는 만들어지지 않는다(RealLLMBlockedError)."""
    settings = settings or get_settings()
    if settings.llm_provider != "anthropic":
        raise NotImplementedError(
            f"LLM provider '{settings.llm_provider}' 구현체는 아직 없다. anthropic만 지원한다(ADR-003)."
        )
    return AnthropicLLM(
        model,
        api_key=settings.anthropic_api_key,
        max_output_tokens=max_output_tokens,
        confirm_large_model=confirm_large_model,
    )


def build_real_vision(
    model: str,
    *,
    max_output_tokens: int,
    confirm_large_model: bool = False,
    settings: Settings | None = None,
) -> AnthropicVision:
    """사진을 읽는 실제 비전 클라이언트(OCR 채택 b). pytest 안에서는 만들어지지 않는다."""
    settings = settings or get_settings()
    return AnthropicVision(
        model,
        api_key=settings.anthropic_api_key,
        max_output_tokens=max_output_tokens,
        confirm_large_model=confirm_large_model,
    )
