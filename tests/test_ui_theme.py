"""화면 디자인의 약속을 코드로 고정한다: 색 대비, 설정과 상수의 일치, 쓰지 않기로 한 CSS·기호."""

import re
import tomllib
from pathlib import Path

import pytest

from flipfact.ui import theme

ROOT = Path(__file__).resolve().parents[1]
THEME_TOML = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))[
    "theme"
]
UI_SOURCES = [ROOT / "src" / "flipfact" / "ui" / name for name in ("page.py", "view.py", "html.py")]
# 이모지·그림 기호 범위. 화살표(→)와 가운뎃점(·)은 글자로 쓰므로 포함하지 않는다.
SYMBOLS = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f]")


def test_contrast_ratio_matches_known_values() -> None:
    assert theme.contrast_ratio("#000000", "#FFFFFF") == pytest.approx(21.0)
    assert theme.contrast_ratio("#777777", "#777777") == pytest.approx(1.0)


@pytest.mark.parametrize(("fg", "bg"), theme.TEXT_PAIRS)
def test_every_text_color_pair_reaches_4_5_to_1(fg: str, bg: str) -> None:
    ratio = theme.contrast_ratio(theme.PALETTE[fg], theme.PALETTE[bg])

    assert ratio >= 4.5, f"{fg} on {bg}: {ratio:.2f}"


def test_lines_reach_3_to_1_against_the_paper() -> None:
    assert theme.contrast_ratio(theme.PALETTE["rule"], theme.PALETTE["paper"]) >= 3.0


def test_the_three_verdict_colors_are_distinguishable_in_lightness() -> None:
    """색각 이상에서 색상 차이가 사라져도 글자와 모양이 남도록, 색 자체도 서로 달라야 한다."""
    colors = [theme.PALETTE[k] for k in ("red", "amber", "gray")]

    assert len(set(colors)) == 3


def test_streamlit_theme_uses_the_same_values_as_the_palette() -> None:
    p = theme.PALETTE

    assert THEME_TOML["base"] == "light"
    assert THEME_TOML["primaryColor"] == p["red"]
    assert THEME_TOML["backgroundColor"] == p["paper"]
    assert THEME_TOML["secondaryBackgroundColor"] == p["surface"]
    assert THEME_TOML["textColor"] == p["ink"]
    assert THEME_TOML["font"] == theme.SANS_STACK
    assert THEME_TOML["codeFont"] == theme.MONO_STACK
    assert THEME_TOML["baseRadius"] == "none"


def test_the_toolbar_setting_survives_next_to_the_theme() -> None:
    settings = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))

    assert settings["client"]["toolbarMode"] == "minimal"


def test_only_system_fonts_are_used_so_no_font_file_is_downloaded() -> None:
    css = theme.build_css()

    assert "@font-face" not in css and "fonts.googleapis" not in css and "url(" not in css
    assert "fontFaces" not in (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")


def test_css_declares_every_palette_color_as_a_variable() -> None:
    css = theme.build_css()

    for key, value in theme.PALETTE.items():
        assert f"--ff-{key.replace('_', '-')}: {value};" in css


def test_css_has_no_gradients_shadows_or_rounded_corners() -> None:
    css = theme.build_css()

    assert "gradient" not in css
    for value in re.findall(r"box-shadow:\s*([^;]+);", css):
        assert value.strip() == "none", value
    for value in re.findall(r"border-radius:\s*([^;]+);", css):
        assert value.strip().replace("!important", "").strip() in ("0", "none"), value


def test_css_keeps_the_body_narrow_and_handles_phones_motion_and_print() -> None:
    css = theme.build_css()

    assert f"max-width: {theme.CONTENT_WIDTH_PX}px" in css
    assert "@media (max-width: 640px)" in css
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert "@media print" in css


def test_numbers_use_the_monospace_stack() -> None:
    css = theme.build_css()

    assert re.search(r"\.ff-mono[^{]*\{[^}]*font-family:\s*var\(--ff-mono\)", css)
    assert re.search(r"\.ff-num[^{]*\{[^}]*font-family:\s*var\(--ff-mono\)", css)


@pytest.mark.parametrize("path", UI_SOURCES + [ROOT / "src" / "flipfact" / "ui" / "style.css"])
def test_no_emoji_or_pictograph_in_the_ui_files(path: Path) -> None:
    assert not SYMBOLS.search(path.read_text(encoding="utf-8")), path.name
