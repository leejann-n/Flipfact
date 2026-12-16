"""터미널 GIF 도구 테스트. 글꼴은 Pillow 기본 글꼴을 쓴다(너비 계산만 본다)."""

from pathlib import Path

from PIL import Image, ImageFont

from flipfact.demo.terminal_gif import DemoStyle, render_example, save_gif, wrap_block, wrap_text

FONT = ImageFont.load_default()


def test_wrap_keeps_every_character_and_respects_width() -> None:
    text = "abcdefghij" * 20

    pieces = wrap_text(text, FONT, 200)

    assert "".join(pieces) == text  # 글자는 바뀌지 않고 줄만 나뉜다
    assert len(pieces) > 1
    assert all(FONT.getlength(p) <= 200 + FONT.getlength("w") for p in pieces)


def test_blank_lines_and_newlines_survive() -> None:
    assert wrap_block("a\n\nb", FONT, 200) == ["a", "", "b"]


def test_frames_type_then_reveal_then_hold(tmp_path: Path) -> None:
    style = DemoStyle(width=300, height=120, typing_step=3, reveal_lines=2, hold_ms=1000)

    frames = render_example("run it", "line1\nline2\nline3\nline4", FONT, style)

    durations = [ms for _, ms in frames]
    assert durations[-1] == 1000  # 마지막 결과는 오래 보여 준다
    assert durations[0] == style.type_ms
    assert len(frames) > 5
    path = tmp_path / "d.gif"
    save_gif(frames, str(path))
    with Image.open(path) as gif:
        # Pillow는 같은 모양의 이웃 프레임을 합치고 시간을 더한다. 전체 길이는 같아야 한다.
        assert gif.n_frames <= len(frames)
        total = 0
        for index in range(gif.n_frames):
            gif.seek(index)
            total += gif.info["duration"]
        assert total == sum(durations)
