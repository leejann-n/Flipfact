"""화면 디자인의 약속을 코드로 고정한다: 색 대비, 설정과 상수의 일치, 쓰지 않기로 한 CSS·기호."""

import colorsys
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


@pytest.mark.parametrize(("fg", "bg"), theme.NON_TEXT_PAIRS)
def test_decoration_colors_reach_3_to_1_against_their_background(fg: str, bg: str) -> None:
    """글자가 아닌 장식(밑줄·윗선)은 WCAG 비텍스트 대비 3:1을 넘어야 한다."""
    ratio = theme.contrast_ratio(theme.PALETTE[fg], theme.PALETTE[bg])

    assert ratio >= 3.0, f"{fg} on {bg}: {ratio:.2f}"


def test_the_background_is_white_and_the_card_face_a_very_light_gray() -> None:
    p = theme.PALETTE

    assert p["bg"] == "#FFFFFF"
    assert 1.05 < theme.contrast_ratio(p["surface"], p["bg"]) < 1.2  # 흰색과 구분되지만 아주 옅다
    r, g, b = (int(p["surface"][i : i + 2], 16) for i in (1, 3, 5))
    assert abs(r - g) <= 4 and abs(g - b) <= 6  # 누런 기가 없다(색 치우침이 작다)


ZONES = ("band", "panel", "surface", "inset")  # 소개 띠, 입력 패널, 판정 카드, 투명성 패널


def test_the_four_zones_have_four_different_backgrounds_that_are_not_white() -> None:
    p = theme.PALETTE

    assert len({p[z] for z in ZONES}) == 4
    for zone in ZONES:
        assert theme.contrast_ratio(p[zone], p["bg"]) > 1.05, zone  # 흰색과 구분된다


def test_the_intro_band_is_a_very_pale_pink_the_input_panel_a_gray_and_the_inset_not_pink() -> None:
    p = theme.PALETTE

    assert 320 <= _hue(p["band"]) <= 350 and _saturation(p["band"]) > 0.5  # 옅은 핑크
    assert _saturation(p["panel"]) < 0.2 or abs(_hue(p["panel"]) - 240) < 30  # 회색(치우침 작음)
    r, g, b = (int(p["panel"][i : i + 2], 16) for i in (1, 3, 5))
    assert max(r, g, b) - min(r, g, b) <= 8
    r, g, b = (int(p["inset"][i : i + 2], 16) for i in (1, 3, 5))
    assert b > r + 8  # 투명성 패널은 카드(회색)와 다르게 청회색 기가 있다


@pytest.mark.parametrize("zone", ["band", "panel", "inset"])
@pytest.mark.parametrize("text", ["ink", "muted"])
def test_body_and_secondary_text_on_every_zone_is_in_the_contrast_list(
    zone: str, text: str
) -> None:
    assert (text, zone) in theme.TEXT_PAIRS


@pytest.mark.parametrize(
    "pair",
    [("rose", "band"), ("rose", "panel"), ("gray", "panel"), ("gray", "inset"), ("amber", "panel")],
)
def test_other_text_colors_that_land_on_a_zone_are_in_the_contrast_list(pair: tuple) -> None:  # type: ignore[type-arg]
    assert pair in theme.TEXT_PAIRS


def test_the_chip_color_replaces_the_old_tint_gray() -> None:
    assert "tint_gray" not in theme.PALETTE


def test_the_two_pinks_are_the_approved_values() -> None:
    assert theme.PALETTE["rose"] == "#B02A6B"  # 글자(제목 강조·탭 글자·링크)
    assert theme.PALETTE["rose_bright"] == "#E0457B"  # 글자가 아닌 장식


def _hue(color: str) -> float:
    r, g, b = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g, b)[0] * 360


def _saturation(color: str) -> float:
    r, g, b = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g, b)[2]


def test_rose_pink_and_the_prohibited_crimson_are_not_confusable() -> None:
    """핑크(글자·장식)와 금지 크림슨이 헷갈리지 않게 색상각과 밝기가 모두 다르다."""
    p = theme.PALETTE

    assert abs(_hue(p["rose"]) - _hue(p["crimson"])) >= 15
    assert theme.contrast_ratio(p["rose"], p["crimson"]) >= 1.3  # 밝기 차이
    # 밝은 핑크는 장식에만 쓴다. 색상각은 가깝지만 훨씬 밝아서 크림슨과 겹치지 않는다.
    assert theme.contrast_ratio(p["rose_bright"], p["crimson"]) >= 2.0


def test_the_limit_stamp_color_is_a_neutral_dark_ink_not_red() -> None:
    """사용한도 성분은 위험 표시처럼 읽히면 안 된다. 먹색(채도가 거의 없는 어두운 색)이다."""
    limit = theme.PALETTE["limit"]

    assert _saturation(limit) < 0.05
    assert theme.contrast_ratio(limit, theme.PALETTE["bg"]) >= 12


def _css_blocks(css: str) -> list[tuple[str, str]]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)  # 주석은 선택자에 섞이지 않게 뗀다
    return [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)]


def test_nothing_about_a_limit_ingredient_uses_the_crimson_or_any_red() -> None:
    """사용한도(limit) 도장·카드·라벨 글자의 CSS에는 크림슨·빨강 변수와 빨강 색값이 없다."""
    blocks = [(s, b) for s, b in _css_blocks(theme.build_css()) if "limit" in s]

    assert len(blocks) >= 3  # 도장, 카드, 라벨 옆 글자
    reds = {theme.PALETTE["crimson"].lower(), "red"}
    for selector, body in blocks:
        assert "--ff-crimson" not in body, selector
        assert not any(color in body.lower() for color in reds), selector
        assert "--ff-limit" in body, selector


def test_crimson_is_only_used_for_the_prohibited_kind_and_the_error_box() -> None:
    for selector, body in _css_blocks(theme.build_css()):
        if "--ff-crimson" in body and not selector.startswith(":root"):
            assert "prohibited" in selector or "stAlertContentError" in selector, selector


def test_the_three_stamp_kinds_differ_in_border_shape_as_well_as_color() -> None:
    css = theme.build_css()

    def border(kind: str) -> str:
        m = re.search(rf"\.ff-stamp-{kind}\s*\{{[^}}]*?border:\s*([^;]+);", css)
        assert m, kind
        return m.group(1)

    assert "double" in border("prohibited")
    assert "dashed" in border("conditional")
    assert re.search(r"\bsolid\b", border("limit"))


def test_the_highlight_is_a_single_pink_whatever_the_verdict() -> None:
    css = theme.build_css()

    assert "ff-hl-" not in css
    hl = next(body for sel, body in _css_blocks(css) if sel.endswith("a.ff-hl"))
    assert "var(--ff-rose-tint)" in hl and "var(--ff-rose-bright)" in hl


def test_bright_pink_is_only_used_for_decoration_never_for_text_color() -> None:
    for selector, body in _css_blocks(theme.build_css()):
        if selector.startswith(":root"):
            continue
        for decl in body.split(";"):
            if "--ff-rose-bright" in decl:
                assert not re.match(r"\s*color\s*:", decl), (selector, decl)


def test_pink_text_color_is_used_only_for_links_and_the_selected_tab() -> None:
    """글자 로즈는 링크와 선택된 탭 글자에만 쓴다(제목 "Fact"는 테마 primaryColor가 칠한다)."""
    uses = [
        sel
        for sel, body in _css_blocks(theme.build_css())
        if re.search(r"(^|;)\s*color:\s*var\(--ff-rose\)", body) and not sel.startswith(":root")
    ]

    assert uses
    for selector in uses:
        assert selector.endswith(" a") or 'aria-selected="true"' in selector, selector


def test_the_active_tab_underline_and_label_top_line_use_the_bright_pink() -> None:
    css = theme.build_css()

    # 활성 탭 밑줄: 이 Streamlit 버전은 react-aria의 SelectionIndicator다(브라우저로 확인)
    tab = next(body for sel, body in _css_blocks(css) if "SelectionIndicator" in sel)
    label = next(body for sel, body in _css_blocks(css) if sel == ".ff-label")
    assert "var(--ff-rose-bright)" in tab
    assert re.search(r"border-top:\s*\d+px solid var\(--ff-rose-bright\)", label)


def test_korean_text_uses_the_body_font_and_only_numbers_are_monospace() -> None:
    """요약 줄·소제목·라벨 제목의 한글이 고정폭으로 나오던 것을 고쳤다."""
    css = theme.build_css()
    korean = [
        ".ff-summary",
        '[data-testid="stMainBlockContainer"] h3',
        ".ff-label-title",
        ".ff-tag",
    ]

    for selector in korean:
        body = next(b for s, b in _css_blocks(css) if s == selector)
        assert "var(--ff-mono)" not in body, selector
    for selector in (".ff-num",):
        body = next(b for s, b in _css_blocks(css) if selector in s)
        assert "var(--ff-mono)" in body


def test_korean_words_are_not_broken_in_the_middle_and_each_ingredient_is_one_chunk() -> None:
    css = theme.build_css()

    main = next(b for s, b in _css_blocks(css) if s == '[data-testid="stMainBlockContainer"]')
    ing = next(b for s, b in _css_blocks(css) if s == ".ff-ing")
    assert "word-break: keep-all" in main and "overflow-wrap: break-word" in main
    assert "display: inline-block" in ing and "max-width: 100%" in ing


def test_keep_all_also_reaches_the_paragraphs_because_streamlit_sets_its_own_word_break() -> None:
    """Streamlit은 p 요소에 직접 word-break: break-word를 건다. 상속만으로는 한글이 중간에서 끊긴다
    (브라우저로 "아닙니/다."를 확인했다). 하위 요소 전체에 keep-all을 직접 건다."""
    blocks = _css_blocks(theme.build_css())

    body = next(b for s, b in blocks if s == '[data-testid="stMainBlockContainer"] *')
    assert "word-break: keep-all" in body and "overflow-wrap: break-word" in body


def test_numbers_and_hyphenated_chunks_never_break_inside() -> None:
    blocks = _css_blocks(theme.build_css())

    for selector in (".ff-nb", ".ff-num"):
        body = next(
            b for s, b in blocks if selector in [x.strip() for x in s.split(",")] and "nowrap" in b
        )
        assert "white-space: nowrap" in body, selector


def test_links_inside_the_footnote_popover_are_rose_too() -> None:
    """각주 팝오버는 본문 밖(포털)에 그려져서 본문용 링크 규칙이 닿지 않는다. 기본 파랑이 보였다."""
    blocks = _css_blocks(theme.build_css())

    body = next(b for s, b in blocks if s == '[data-testid="stPopoverBody"] a')
    assert "color: var(--ff-rose)" in body


def test_streamlit_theme_uses_the_same_values_as_the_palette() -> None:
    p = theme.PALETTE

    assert THEME_TOML["base"] == "light"
    assert THEME_TOML["primaryColor"] == p["rose"]
    assert THEME_TOML["backgroundColor"] == p["bg"]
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


# --- U5d: Cloud 상단 줄, 구역 바탕, 칩, 작은 목록 ---


def _rule_block(css: str, selector: str) -> str:
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert match, f"{selector} 규칙이 없다"
    return match.group(1)


def test_the_body_top_padding_clears_the_streamlit_header_on_desktop_and_phone() -> None:
    css = theme.build_css()
    desktop = _rule_block(css, '[data-testid="stMainBlockContainer"]')
    top = float(re.search(r"padding:\s*([\d.]+)rem", desktop).group(1))  # type: ignore[union-attr]
    phone = css[css.index("@media (max-width: 640px)") :]
    phone_top = float(
        re.search(r'stMainBlockContainer"\]\s*\{\s*padding:\s*([\d.]+)rem', phone).group(1)  # type: ignore[union-attr]
    )

    assert top >= theme.STREAMLIT_HEADER_REM + 1  # 상단 줄 높이 + 여유
    assert phone_top >= theme.STREAMLIT_HEADER_REM + 1


def test_each_zone_container_paints_its_own_background_from_the_palette() -> None:
    css = theme.build_css()

    assert "background: var(--ff-band)" in _rule_block(css, ".st-key-ff-intro")
    assert "background: var(--ff-panel)" in _rule_block(css, '[class*="st-key-ff-panel"]')
    assert "background: var(--ff-inset)" in _rule_block(css, '[class*="st-key-ff-transparency"]')
    assert "background: var(--ff-surface)" in _rule_block(css, ".ff-face")


def test_the_transparency_panel_differs_from_a_verdict_card_in_more_than_color() -> None:
    css = theme.build_css()

    inset = _rule_block(css, '[class*="st-key-ff-transparency"]')
    assert "dotted" in inset  # 색만으로 구분하지 않는다(카드는 실선·굵은 왼쪽 선)


def test_the_page_uses_exactly_the_container_keys_the_css_styles() -> None:
    page = (ROOT / "src" / "flipfact" / "ui" / "page.py").read_text(encoding="utf-8")

    for key in ('key="ff-intro"', 'key="ff-panel-demo"', 'key="ff-panel-live"'):
        assert key in page, key
    assert 'key=f"ff-transparency-{scope}"' in page


def test_a_zero_chip_is_faded_by_color_and_line_not_by_opacity() -> None:
    """opacity로 흐리게 하면 글자 대비가 4.5:1 밑으로 내려간다."""
    css = theme.build_css()
    block = _rule_block(css, ".ff-count-zero")

    assert "opacity" not in block
    assert "color: var(--ff-muted)" in block and "var(--ff-rule)" in block


def test_chips_are_small_flat_boxes_with_the_number_in_the_stamp_color() -> None:
    css = theme.build_css()

    assert "border: 1px solid" in _rule_block(css, ".ff-count")
    assert "var(--ff-crimson)" in _rule_block(
        css, ".ff-count-prohibited:not(.ff-count-zero) .ff-count-num"
    )
    assert "var(--ff-amber)" in _rule_block(
        css, ".ff-count-conditional:not(.ff-count-zero) .ff-count-num"
    )
    assert "var(--ff-limit)" in _rule_block(
        css, ".ff-count-limit:not(.ff-count-zero) .ff-count-num"
    )


def test_the_focus_list_is_smaller_and_tighter_than_the_body_text() -> None:
    css = theme.build_css()
    block = _rule_block(css, ".ff-focus-list")

    size = float(re.search(r"font-size:\s*([\d.]+)rem", block).group(1))  # type: ignore[union-attr]
    line = float(re.search(r"line-height:\s*([\d.]+)", block).group(1))  # type: ignore[union-attr]
    assert size <= 0.85 and line <= 1.5
