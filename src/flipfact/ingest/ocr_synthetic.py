"""한국어 전성분 원문으로 만드는 합성 성분표 이미지 (보조 평가, ADR-028).

정답이 원문 그대로라 사람 확인이 필요 없지만, **실제 사진보다 쉬울 수 있다.** 인쇄 질감, 포장의
곡면, 복잡한 배경이 없다. 시드와 글꼴 파일이 같으면 결과가 같다.
"""

import random
from collections.abc import Mapping, Sequence
from typing import Literal

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pydantic import BaseModel

from flipfact import config

VARIANTS = ("clean", "blur", "tilt", "glare")
HEADER = "[전성분] "
BACKGROUND = (250, 248, 244)
INK = (25, 25, 25)
LINE_SPACING = 1.35


class SyntheticSpec(BaseModel):
    product_id: str
    split: Literal["dev", "test"]
    variant: str


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    """실제 한국어 라벨처럼 낱말 중간에서도 줄을 바꾼다. 글자를 더하거나 빼지 않는다."""
    lines = [""]
    for char in text:
        if lines[-1] and font.getlength(lines[-1] + char) > max_width:
            lines.append(char)
        else:
            lines[-1] += char
    return lines


def render_label(
    text: str, font: ImageFont.FreeTypeFont, *, width: int, margin: int
) -> Image.Image:
    lines = wrap_text(" ".join(text.split()), font, width - 2 * margin)
    step = int(font.size * LINE_SPACING)
    image = Image.new("RGB", (width, 2 * margin + step * len(lines)), BACKGROUND)
    draw = ImageDraw.Draw(image)
    for number, line in enumerate(lines):
        draw.text((margin, margin + number * step), line, font=font, fill=INK)
    return image


def _blur(image: Image.Image, rng: random.Random) -> Image.Image:
    return image.filter(ImageFilter.GaussianBlur(rng.uniform(*config.OCR_SYNTH_BLUR_RADIUS)))


def _tilt(image: Image.Image, rng: random.Random) -> Image.Image:
    angle = rng.uniform(*config.OCR_SYNTH_TILT_DEGREES) * rng.choice((-1, 1))
    return image.rotate(
        angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(120, 110, 100)
    )


def _glare(image: Image.Image, rng: random.Random) -> Image.Image:
    """글자 위에 타원형 반사광을 얹는다."""
    w, h = image.size
    cx, cy = rng.uniform(0.25, 0.75) * w, rng.uniform(0.25, 0.75) * h
    rx, ry = w * config.OCR_SYNTH_GLARE_SIZE, max(h * config.OCR_SYNTH_GLARE_SIZE, 40)
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=235)
    mask = mask.filter(ImageFilter.GaussianBlur(min(rx, ry) / 2))
    return Image.composite(Image.new("RGB", image.size, "white"), image, mask)


_EFFECTS = {"blur": _blur, "tilt": _tilt, "glare": _glare}


def apply_variant(image: Image.Image, variant: str, *, seed: int) -> Image.Image:
    if variant not in VARIANTS:
        raise ValueError(f"알 수 없는 변형: {variant}")
    if variant == "clean":
        return image.copy()
    return _EFFECTS[variant](image, random.Random(seed))


def plan_synthetic(
    dev_ids: Sequence[str],
    test_ids: Sequence[str],
    *,
    counts: Mapping[str, int],
    seed: int,
) -> list[SyntheticSpec]:
    """분할마다 그 분할의 제품만 뽑고 변형을 돌아가며 붙인다."""
    rng = random.Random(seed)
    plan: list[SyntheticSpec] = []
    for split, ids in (("dev", dev_ids), ("test", test_ids)):
        if len(ids) < counts[split]:
            raise ValueError(f"{split} 제품이 {len(ids)}개라 {counts[split]}장을 만들 수 없다")
        chosen = rng.sample(sorted(ids), counts[split])
        plan += [
            SyntheticSpec(product_id=pid, split=split, variant=VARIANTS[n % len(VARIANTS)])
            for n, pid in enumerate(chosen)
        ]
    return plan
