"""터미널처럼 보이는 애니메이션 GIF를 만든다. (README 데모용, Phase 03 M1)

명령이 한 글자씩 입력되고, 실행 결과가 줄 단위로 나타난다.
**결과 문자열은 실제 실행에서 받은 그대로** 쓰고 고치지 않는다.
화면 너비를 넘는 줄은 보여 주기 위해 줄바꿈만 한다(글자는 바뀌지 않는다).
화면 줄 수를 넘으면 터미널처럼 위로 스크롤한다.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont

BACKGROUND = (30, 30, 30)
FOREGROUND = (220, 220, 220)
PROMPT = (110, 200, 110)
DIM = (140, 140, 140)
PROMPT_TEXT = "$ "


@dataclass(frozen=True)
class DemoStyle:
    width: int = 1000
    height: int = 620
    margin: int = 16
    line_height: int = 22
    typing_step: int = 2  # 프레임마다 입력되는 글자 수
    reveal_lines: int = 3  # 프레임마다 나타나는 결과 줄 수
    type_ms: int = 70
    reveal_ms: int = 110
    pause_ms: int = 500
    hold_ms: int = 3500


def wrap_text(
    text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, max_width: int
) -> list[str]:
    """한 줄을 화면 너비에 맞춰 나눈다. 글자는 그대로이고 줄만 나뉜다. 빈 줄은 빈 줄로 둔다."""
    if not text:
        return [""]
    lines: list[str] = []
    current = ""
    for char in text:
        if current and font.getlength(current + char) > max_width:
            lines.append(current)
            current = char
        else:
            current += char
    lines.append(current)
    return lines


def wrap_block(
    text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont, max_width: int
) -> list[str]:
    return [piece for line in text.split("\n") for piece in wrap_text(line, font, max_width)]


def _draw(
    lines: Sequence[tuple[str, tuple[int, int, int]]],
    font,
    style: DemoStyle,  # type: ignore[no-untyped-def]
) -> Image.Image:
    image = Image.new("RGB", (style.width, style.height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    visible = (style.height - 2 * style.margin) // style.line_height
    for row, (text, color) in enumerate(lines[-visible:]):
        draw.text(
            (style.margin, style.margin + row * style.line_height), text, font=font, fill=color
        )
    return image


def render_example(
    command: str,
    output: str,
    font,
    style: DemoStyle,  # type: ignore[no-untyped-def]
) -> list[tuple[Image.Image, int]]:
    """예시 하나의 (프레임, 표시 시간 ms) 목록. 명령 입력, 잠깐 멈춤, 결과 줄 단위 표시, 정지."""
    max_width = style.width - 2 * style.margin
    frames: list[tuple[Image.Image, int]] = []
    for end in [*range(0, len(command), style.typing_step), len(command)]:
        typed = wrap_block(PROMPT_TEXT + command[:end] + "_", font, max_width)
        frames.append((_draw([(line, PROMPT) for line in typed], font, style), style.type_ms))
    typed_done = [(line, PROMPT) for line in wrap_block(PROMPT_TEXT + command, font, max_width)]
    frames.append((_draw(typed_done, font, style), style.pause_ms))
    result = [(line, FOREGROUND) for line in wrap_block(output, font, max_width)]
    for end in [*range(style.reveal_lines, len(result), style.reveal_lines), len(result)]:
        frames.append((_draw([*typed_done, *result[:end]], font, style), style.reveal_ms))
    frames.append((_draw([*typed_done, *result], font, style), style.hold_ms))
    return frames


def save_gif(frames: Sequence[tuple[Image.Image, int]], path: str) -> None:
    """팔레트로 줄여 용량을 낮춰 저장한다."""
    images = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=32) for f, _ in frames]
    images[0].save(
        path,
        save_all=True,
        append_images=images[1:],
        duration=[ms for _, ms in frames],
        loop=0,
        optimize=True,
        disposal=1,
    )
