"""OCR에 넣기 전 이미지 손질. 외부 호출은 없다."""

import io
from pathlib import Path

from PIL import Image, ImageOps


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
