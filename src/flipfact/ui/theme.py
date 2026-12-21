"""화면 디자인의 값: "뒷면 라벨" 컨셉(미색 종이, 거의 검정 글자, 강조색 하나).

색과 글꼴은 여기서 한 번만 정하고, `.streamlit/config.toml`의 `[theme]`과 CSS가 같은 값을 쓴다.
(config.toml은 파이썬 코드를 읽을 수 없어 값을 따로 적고, 테스트가 이 상수와 같은지 비교한다.)

- 강조색은 확정 도장의 진한 빨강 하나다. 조건부(호박)·가능(회색)은 판정 구분용 색이다.
- 색만으로 구분하지 않는다. 판정은 항상 글자와 테두리 모양을 함께 쓴다(색각 이상 고려).
- 글꼴은 시스템 글꼴만 쓴다. 내려받는 글꼴 파일이 없어 외부 요청과 라이선스 부담이 없다.
"""

from __future__ import annotations

from pathlib import Path

PALETTE = {
    "paper": "#F5F0E4",  # 배경(미색 종이)
    "surface": "#EBE4D3",  # 카드 면, 보조 배경
    "ink": "#1C1B18",  # 본문 글자(거의 검정)
    "muted": "#5A5648",  # 보조 글자
    "rule": "#8C8672",  # 선·점선(글자에는 쓰지 않는다)
    "red": "#9E1F19",  # 강조색 = 확정 도장
    "amber": "#8A5300",  # 조건부 도장
    "gray": "#5F5B50",  # 가능, 검사하지 못함
    "tint_red": "#EFD3C6",  # 형광펜 바탕
    "tint_amber": "#F1DFA9",
    "tint_gray": "#E3DED0",
}
SANS_STACK = (
    '"Pretendard", "Noto Sans KR", "Apple SD Gothic Neo", "Malgun Gothic", system-ui, sans-serif'
)
MONO_STACK = '"JetBrains Mono", "D2Coding", ui-monospace, "Cascadia Mono", Consolas, monospace'
CONTENT_WIDTH_PX = 760
WCAG_TEXT_MIN = 4.5  # 본문 글자 대비 기준 (WCAG AA)

# 글자가 실제로 놓이는 (글자색, 배경색) 조합. 테스트가 모두 기준을 넘는지 본다.
TEXT_PAIRS = [
    ("ink", "paper"),
    ("ink", "surface"),
    ("muted", "paper"),
    ("muted", "surface"),
    ("red", "paper"),
    ("red", "surface"),
    ("amber", "paper"),
    ("amber", "surface"),
    ("gray", "paper"),
    ("gray", "surface"),
    ("red", "tint_red"),
    ("amber", "tint_amber"),
    ("gray", "tint_gray"),
    ("ink", "tint_red"),
    ("ink", "tint_amber"),
    ("ink", "tint_gray"),
]

_CSS_FILE = Path(__file__).with_name("style.css")


def _channel(value: int) -> float:
    c = value / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(color: str) -> float:
    r, g, b = (int(color.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG 대비 비율(1~21). 두 색의 상대 밝기 차이."""
    light, dark = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def build_css() -> str:
    """팔레트를 CSS 변수로 선언하고 `style.css`를 붙인다."""
    variables = "\n".join(f"  --ff-{k.replace('_', '-')}: {v};" for k, v in PALETTE.items())
    fonts = f"  --ff-sans: {SANS_STACK};\n  --ff-mono: {MONO_STACK};\n"
    width = f"  --ff-width: {CONTENT_WIDTH_PX}px;\n"
    return f":root {{\n{variables}\n{fonts}{width}}}\n" + _CSS_FILE.read_text(encoding="utf-8")
