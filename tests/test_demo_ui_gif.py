"""UI 데모 GIF 조립 도구 테스트: 합성 프레임만 쓴다(브라우저·서버·글꼴 파일 불필요)."""

from pathlib import Path

import pytest
from PIL import Image, ImageFont

from flipfact.config import (
    DEMO_GIF_CAPTION_HEIGHT,
    DEMO_GIF_MAX_BYTES,
    DEMO_GIF_MAX_SECONDS,
    DEMO_GIF_MIN_SECONDS,
)
from flipfact.demo.ui_gif import (
    Scene,
    add_caption,
    build_frames,
    save_ui_gif,
    total_ms,
    validate_gif,
)

SIZE = (120, 80)


def _solid(color: tuple[int, int, int]) -> Image.Image:
    return Image.new("RGB", SIZE, color)


def _font() -> ImageFont.ImageFont:
    return ImageFont.load_default()


def _scenes(holds: list[int]) -> list[Scene]:
    colors = [(240, 230, 210), (200, 40, 40), (30, 120, 60), (40, 60, 160)]
    return [Scene(_solid(colors[i % len(colors)]), f"장면 {i}", ms) for i, ms in enumerate(holds)]


def test_caption_adds_a_bar_on_top_and_keeps_the_screenshot() -> None:
    shot = _solid((10, 200, 30))
    out = add_caption(shot, "설명", _font())
    assert out.size == (SIZE[0], SIZE[1] + DEMO_GIF_CAPTION_HEIGHT)
    below = out.crop((0, DEMO_GIF_CAPTION_HEIGHT, SIZE[0], out.height))
    assert below.tobytes() == shot.tobytes()  # 스크린샷은 가리지 않는다


def test_caption_bar_differs_from_screenshot_background() -> None:
    out = add_caption(_solid((240, 230, 210)), "설명", _font())
    assert out.getpixel((0, 0)) != (240, 230, 210)


def test_frames_hold_each_scene_for_its_duration() -> None:
    frames = build_frames(_scenes([2000, 3000]), _font(), fade_steps=0, fade_ms=0)
    assert [ms for _, ms in frames] == [2000, 3000]


def test_fades_are_inserted_between_scenes_only() -> None:
    frames = build_frames(_scenes([2000, 3000, 1000]), _font(), fade_steps=2, fade_ms=70)
    assert len(frames) == 3 + 2 * 2  # 장면 3개 + 사이마다 2장
    assert total_ms(frames) == 6000 + 2 * 2 * 70


def test_fade_frames_are_between_the_two_scenes() -> None:
    frames = build_frames(_scenes([1000, 1000]), _font(), fade_steps=1, fade_ms=50)
    first, mid, last = (f for f, _ in frames)
    # 캡션 줄은 무시하고 스크린샷 영역의 한 점만 본다
    y = DEMO_GIF_CAPTION_HEIGHT + 5
    a, b, c = first.getpixel((5, y)), mid.getpixel((5, y)), last.getpixel((5, y))
    assert all(min(a[i], c[i]) <= b[i] <= max(a[i], c[i]) for i in range(3))
    assert b != a and b != c


def test_scene_images_must_share_one_size() -> None:
    scenes = [Scene(_solid((1, 2, 3)), "a", 1000), Scene(Image.new("RGB", (50, 50)), "b", 1000)]
    with pytest.raises(ValueError, match="크기"):
        build_frames(scenes, _font())


def test_empty_scene_list_is_rejected() -> None:
    with pytest.raises(ValueError):
        build_frames([], _font())


def _save(tmp_path: Path, holds: list[int]) -> Path:
    path = tmp_path / "demo.gif"
    save_ui_gif(build_frames(_scenes(holds), _font(), fade_steps=0, fade_ms=0), str(path))
    return path


def test_saved_gif_keeps_total_duration(tmp_path: Path) -> None:
    path = _save(tmp_path, [6000, 6000, 6000])
    with Image.open(path) as gif:
        assert gif.n_frames == 3
        assert gif.info["loop"] == 0  # 무한 반복
    assert validate_gif(path) == pytest.approx(18.0)


def test_validate_accepts_the_range_edges(tmp_path: Path) -> None:
    lo = validate_gif(_save(tmp_path, [int(DEMO_GIF_MIN_SECONDS * 1000)]))
    assert lo == pytest.approx(DEMO_GIF_MIN_SECONDS)
    hi = validate_gif(_save(tmp_path, [int(DEMO_GIF_MAX_SECONDS * 1000)]))
    assert hi == pytest.approx(DEMO_GIF_MAX_SECONDS)


def test_validate_rejects_too_short(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="짧"):
        validate_gif(_save(tmp_path, [int(DEMO_GIF_MIN_SECONDS * 1000) - 100]))


def test_validate_rejects_too_long(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="길"):
        validate_gif(_save(tmp_path, [int(DEMO_GIF_MAX_SECONDS * 1000) + 100]))


def test_validate_rejects_oversize(tmp_path: Path) -> None:
    path = _save(tmp_path, [18000])
    size = path.stat().st_size
    assert size <= DEMO_GIF_MAX_BYTES
    with pytest.raises(ValueError, match="용량"):
        validate_gif(path, max_bytes=size - 1)


def test_validate_accepts_exactly_the_size_limit(tmp_path: Path) -> None:
    path = _save(tmp_path, [18000])
    assert validate_gif(path, max_bytes=path.stat().st_size) == pytest.approx(18.0)


def test_limits_are_the_ones_the_user_asked_for() -> None:
    # 사용자 요청: README 맨 위 GIF는 전체 15~20초. 용량 상한은 5MB.
    assert DEMO_GIF_MIN_SECONDS == 15.0
    assert DEMO_GIF_MAX_SECONDS == 20.0
    assert DEMO_GIF_MAX_BYTES == 5 * 1024 * 1024


def test_saved_gif_keeps_many_colors(tmp_path: Path) -> None:
    # 종이 질감과 작은 글자의 경계 색이 뭉개지지 않아야 한다(색 수가 너무 적으면 실패)
    shot = Image.new("RGB", SIZE)
    shot.putdata(
        [(x * 2 % 256, y * 3 % 256, (x + y) % 256) for y in range(SIZE[1]) for x in range(SIZE[0])]
    )
    path = tmp_path / "rich.gif"
    save_ui_gif([(shot, 1000)], str(path))
    with Image.open(path) as gif:
        colors = len(set(gif.convert("RGB").get_flattened_data()))
    assert colors > 64
