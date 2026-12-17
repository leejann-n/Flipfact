"""OCR에 넣기 전 이미지 손질. 외부 호출은 없다."""

import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from flipfact import config


def load_image(path: Path) -> Image.Image:
    """EXIF 회전을 적용한 RGB 이미지. 휴대전화 사진은 회전 정보가 따로 있는 경우가 많다."""
    with Image.open(path) as image:
        return ImageOps.exif_transpose(image).convert("RGB")


def limit_long_edge(image: Image.Image, max_px: int) -> Image.Image:
    """긴 변이 `max_px`를 넘으면 비율을 지켜 줄인다. 키우지는 않는다."""
    scale = max_px / max(image.size)
    if scale >= 1:
        return image
    size = (round(image.width * scale), round(image.height * scale))
    return image.resize(size, Image.Resampling.LANCZOS)


def to_jpeg_bytes(image: Image.Image, *, quality: int) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


def enhance_contrast(image: Image.Image) -> Image.Image:
    """밝기 분포의 양 끝을 0과 255로 늘린다. 흐리고 바랜 라벨용."""
    return ImageOps.autocontrast(image, cutoff=config.OCR_AUTOCONTRAST_CUTOFF)


def estimate_skew(image: Image.Image) -> float:
    """글줄을 수평으로 만드는 회전 각도(도, 양수는 반시계).

    글줄이 수평일수록 가로줄별 글자 픽셀 수의 편차가 크다. 각도를 바꿔 가며 그 값이 가장 큰 것을
    고른다. 곡면·원근 왜곡은 바로잡지 못한다.
    """
    gray = ImageOps.grayscale(image)
    gray.thumbnail((config.OCR_DESKEW_SAMPLE_PX, config.OCR_DESKEW_SAMPLE_PX))
    pixels = np.asarray(gray, dtype=np.float32)
    ink = pixels < pixels.mean() - pixels.std()
    if ink.mean() > 0.5:  # 어두운 바탕에 밝은 글씨
        ink = ~ink
    mask = Image.fromarray(ink.astype(np.uint8) * 255)

    def sharpness(angle: float) -> float:
        rows = np.asarray(mask.rotate(angle, fillcolor=0), dtype=np.float32).sum(axis=1)
        return float(np.var(np.diff(rows)))

    steps = round(config.OCR_DESKEW_MAX_DEGREES / config.OCR_DESKEW_STEP_DEGREES)
    angles = [i * config.OCR_DESKEW_STEP_DEGREES for i in range(-steps, steps + 1)]
    return max(angles, key=lambda a: (sharpness(a), -abs(a)))


def deskew(image: Image.Image) -> Image.Image:
    """기울기를 바로잡는다. 거의 수평이면 그대로 돌려준다."""
    angle = estimate_skew(image)
    if abs(angle) < config.OCR_DESKEW_MIN_DEGREES:
        return image
    return image.rotate(
        angle, expand=True, fillcolor=(255, 255, 255), resample=Image.Resampling.BICUBIC
    )
