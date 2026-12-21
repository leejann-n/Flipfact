"""UI 데모 GIF 조립: 화면 캡처 여러 장을 설명 줄과 함께 하나의 GIF로 묶는다.

캡처는 브라우저(Playwright)에서 찍고, 여기서는 이미지 조립과 길이·용량 검사만 한다.
외부 호출이 없다. 설명 줄은 스크린샷 위에 따로 붙여서 화면을 가리지 않는다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from flipfact.config import (
    DEMO_GIF_CAPTION_BACKGROUND,
    DEMO_GIF_CAPTION_FOREGROUND,
    DEMO_GIF_CAPTION_HEIGHT,
    DEMO_GIF_FADE_MS,
    DEMO_GIF_FADE_STEPS,
    DEMO_GIF_MAX_BYTES,
    DEMO_GIF_MAX_SECONDS,
    DEMO_GIF_MIN_SECONDS,
    DEMO_GIF_PALETTE_COLORS,
)

Frame = tuple[Image.Image, int]  # (이미지, 보여 주는 시간 ms)
_CAPTION_PADDING = 16


@dataclass(frozen=True)
class Scene:
    """한 장면: 캡처 한 장과 그 위에 쓸 설명, 보여 줄 시간."""

    image: Image.Image
    caption: str
    hold_ms: int


def add_caption(shot: Image.Image, text: str, font: ImageFont.ImageFont) -> Image.Image:
    """스크린샷 위쪽에 설명 줄을 붙인다. 캔버스를 키우므로 스크린샷은 그대로 보존된다."""
    width, height = shot.size
    out = Image.new("RGB", (width, height + DEMO_GIF_CAPTION_HEIGHT), DEMO_GIF_CAPTION_BACKGROUND)
    out.paste(shot.convert("RGB"), (0, DEMO_GIF_CAPTION_HEIGHT))
    draw = ImageDraw.Draw(out)
    draw.text(
        (_CAPTION_PADDING, DEMO_GIF_CAPTION_HEIGHT // 2),
        text,
        font=font,
        fill=DEMO_GIF_CAPTION_FOREGROUND,
        anchor="lm",
    )
    return out


def build_frames(
    scenes: Sequence[Scene],
    font: ImageFont.ImageFont,
    *,
    fade_steps: int = DEMO_GIF_FADE_STEPS,
    fade_ms: int = DEMO_GIF_FADE_MS,
) -> list[Frame]:
    """장면마다 설명을 붙이고, 장면 사이에만 짧은 크로스페이드를 끼운다."""
    if not scenes:
        raise ValueError("장면이 하나도 없다.")
    if len({scene.image.size for scene in scenes}) != 1:
        raise ValueError("모든 장면의 이미지 크기가 같아야 한다.")
    shots = [add_caption(scene.image, scene.caption, font) for scene in scenes]
    frames: list[Frame] = []
    for i, scene in enumerate(scenes):
        frames.append((shots[i], scene.hold_ms))
        if i + 1 < len(scenes):
            for step in range(1, fade_steps + 1):
                alpha = step / (fade_steps + 1)
                frames.append((Image.blend(shots[i], shots[i + 1], alpha), fade_ms))
    return frames


def total_ms(frames: Sequence[Frame]) -> int:
    return sum(ms for _, ms in frames)


def save_ui_gif(frames: Sequence[Frame], path: str) -> None:
    """팔레트로 줄여 저장한다. 무한 반복."""
    images = [
        f.convert("P", palette=Image.Palette.ADAPTIVE, colors=DEMO_GIF_PALETTE_COLORS)
        for f, _ in frames
    ]
    images[0].save(
        path,
        save_all=True,
        append_images=images[1:],
        duration=[ms for _, ms in frames],
        loop=0,
        optimize=True,
        disposal=1,
    )


def validate_gif(
    path: Path,
    *,
    min_seconds: float = DEMO_GIF_MIN_SECONDS,
    max_seconds: float = DEMO_GIF_MAX_SECONDS,
    max_bytes: int = DEMO_GIF_MAX_BYTES,
) -> float:
    """저장된 파일에서 실제 길이와 용량을 읽어 범위를 벗어나면 에러. 길이(초)를 돌려준다."""
    size = path.stat().st_size
    if size > max_bytes:
        raise ValueError(f"GIF 용량이 너무 크다: {size}B > {max_bytes}B")
    with Image.open(path) as gif:
        durations = []
        for index in range(gif.n_frames):
            gif.seek(index)
            durations.append(int(gif.info["duration"]))
    seconds = sum(durations) / 1000
    if seconds < min_seconds:
        raise ValueError(f"GIF가 너무 짧다: {seconds:.1f}초 < {min_seconds}초")
    if seconds > max_seconds:
        raise ValueError(f"GIF가 너무 길다: {seconds:.1f}초 > {max_seconds}초")
    return seconds
