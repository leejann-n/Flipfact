"""전처리: 대비 향상과 기울기 보정."""

import pytest
from PIL import Image, ImageDraw

from flipfact.ocr.preprocess import deskew, enhance_contrast, estimate_skew


def _striped(angle: float) -> Image.Image:
    """글줄처럼 검은 띠가 있는 흰 종이를 `angle`도 돌린다(양수는 반시계)."""
    image = Image.new("RGB", (600, 400), "white")
    draw = ImageDraw.Draw(image)
    for top in range(60, 340, 40):
        draw.rectangle((60, top, 540, top + 8), fill="black")
    return image.rotate(angle, expand=False, fillcolor="white", resample=Image.Resampling.BICUBIC)


@pytest.mark.parametrize("angle", [-6.0, 4.0])
def test_estimate_skew_finds_the_rotation_that_levels_the_lines(angle: float) -> None:
    assert estimate_skew(_striped(angle)) == pytest.approx(-angle, abs=0.5)


def test_deskew_leaves_a_level_image_untouched() -> None:
    level = _striped(0.0)

    assert deskew(level).tobytes() == level.tobytes()
    assert abs(estimate_skew(deskew(_striped(5.0)))) <= 0.5


def test_enhance_contrast_stretches_a_faded_image() -> None:
    faded = Image.new("RGB", (100, 100), (170, 170, 170))
    ImageDraw.Draw(faded).rectangle((0, 0, 99, 49), fill=(120, 120, 120))

    low, high = enhance_contrast(faded).convert("L").getextrema()

    assert low <= 2 and high >= 253
