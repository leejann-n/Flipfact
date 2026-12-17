"""OCR 보조 평가용 합성 성분표 이미지 (ADR-028). 시드와 글꼴이 같으면 결과가 같다."""

from collections import Counter

import pytest
from PIL import Image, ImageChops, ImageFont

from flipfact.ingest.ocr_synthetic import (
    VARIANTS,
    apply_variant,
    plan_synthetic,
    render_label,
    wrap_text,
)

TEXT = "정제수, 글리세린, 나이아신아마이드, 1,2-헥산다이올, 판테놀, 향료"


@pytest.fixture
def font() -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=24)


def test_wrap_keeps_every_character_and_stays_inside_the_width(font) -> None:
    lines = wrap_text(TEXT, font, 150)

    assert "".join(lines) == TEXT
    assert len(lines) > 1
    assert all(font.getlength(line) <= 150 for line in lines)


def test_render_label_is_deterministic(font) -> None:
    first = render_label(TEXT, font, width=400, margin=20)

    assert first.mode == "RGB" and first.width == 400
    assert (
        ImageChops.difference(first, render_label(TEXT, font, width=400, margin=20)).getbbox()
        is None
    )


@pytest.mark.parametrize("variant", [v for v in VARIANTS if v != "clean"])
def test_each_variant_changes_the_image_and_is_reproducible(font, variant: str) -> None:
    base = render_label(TEXT, font, width=400, margin=20)

    changed = apply_variant(base, variant, seed=1)

    assert changed.tobytes() != base.tobytes()
    assert changed.tobytes() == apply_variant(base, variant, seed=1).tobytes()


def test_clean_variant_keeps_the_image(font) -> None:
    base = Image.new("RGB", (10, 10), "white")

    assert apply_variant(base, "clean", seed=1).tobytes() == base.tobytes()


def test_unknown_variant_is_rejected() -> None:
    with pytest.raises(ValueError):
        apply_variant(Image.new("RGB", (10, 10)), "sepia", seed=1)


def test_plan_takes_products_from_their_own_split_and_balances_variants() -> None:
    dev = [f"d{n:02d}" for n in range(20)]
    test = [f"t{n:02d}" for n in range(15)]

    plan = plan_synthetic(dev, test, counts={"dev": 8, "test": 4}, seed=3)

    assert [p.split for p in plan] == ["dev"] * 8 + ["test"] * 4
    assert all(p.product_id.startswith(p.split[0]) for p in plan)
    assert len({p.product_id for p in plan}) == 12
    assert Counter(p.variant for p in plan if p.split == "dev") == {v: 2 for v in VARIANTS}
    assert plan == plan_synthetic(list(reversed(dev)), test, counts={"dev": 8, "test": 4}, seed=3)


def test_plan_refuses_when_a_split_has_too_few_products() -> None:
    with pytest.raises(ValueError):
        plan_synthetic(["d1"], ["t1"], counts={"dev": 2, "test": 1}, seed=3)
