"""화면 디자인의 값: "뒷면 라벨" 컨셉(흰 바탕, 거의 검정 글자, 로즈 핑크 포인트).

구역마다 바탕이 다르다(U5d): 소개 띠 `band`(옅은 핑크), 입력 패널 `panel`(회색), 판정 카드 `surface`
(옅은 회색 + 굵은 왼쪽 선), 투명성 패널 `inset`(청회색 + 점선). 전성분 라벨은 흰색이다.

색과 글꼴은 여기서 한 번만 정하고, `.streamlit/config.toml`의 `[theme]`과 CSS가 같은 값을 쓴다.
(config.toml은 파이썬 코드를 읽을 수 없어 값을 따로 적고, 테스트가 이 상수와 같은지 비교한다.)

- 포인트는 로즈 핑크 두 가지다. 글자(제목 강조·탭 글자·링크)는 진한 `rose`, 글자가 아닌 장식
  (활성 탭 밑줄, 라벨 윗선, 형광펜 밑줄)은 더 밝은 `rose_bright`. 형광펜 바탕은 `rose_tint` 하나다.
- 도장은 규정 종류의 색이다. 금지 = 크림슨(이중선), 조건부 금지 = 호박색(점선),
  사용한도 = 먹색(실선).
  사용한도 성분에는 크림슨·빨강을 쓰지 않는다(합법적인 한도 성분이 위험 표시처럼 읽히면 안 된다).
- 색만으로 구분하지 않는다. 도장은 항상 글자와 테두리 모양을 함께 쓴다(색각 이상 고려).
- 글꼴은 시스템 글꼴만 쓴다. 내려받는 글꼴 파일이 없어 외부 요청과 라이선스 부담이 없다.
"""

from __future__ import annotations

from pathlib import Path

PALETTE = {
    "bg": "#FFFFFF",  # 배경(흰색)
    "surface": "#F1F1F4",  # 판정 카드 면, 보조 배경(옅은 회색)
    "band": "#FCEEF4",  # 맨 위 소개 띠(아주 옅은 핑크)
    "panel": "#E8E8ED",  # 예시 고르기·입력 영역 패널(옅은 회색, 카드보다 한 단계 진하다)
    "inset": "#E7EEF4",  # 투명성 패널(옅은 청회색. 카드와 다른 구역이라는 표시)
    "ink": "#1A1A1A",  # 본문 글자(거의 검정)
    "muted": "#5C5C63",  # 보조 글자
    "rule": "#DCDCE1",  # 장식 선(정보를 담지 않는다. 글자에는 쓰지 않는다)
    "rose": "#B02A6B",  # 포인트 글자: 제목 강조·탭 글자·링크
    "rose_bright": "#E0457B",  # 포인트 장식(글자 아님): 활성 탭 밑줄, 라벨 윗선, 형광펜 밑줄
    "rose_tint": "#FBE0EB",  # 형광펜 바탕(판정 종류와 상관없이 하나)
    "crimson": "#8A0B1B",  # 금지 도장 (이중 테두리)
    "limit": "#262626",  # 사용한도 도장(먹색, 실선)
    "amber": "#8A5300",  # 조건부 금지 도장 (점선)
    "gray": "#5F5F66",  # 검사하지 못한 성분, 매칭 확실성 글자
}
SANS_STACK = (
    '"Pretendard", "Noto Sans KR", "Apple SD Gothic Neo", "Malgun Gothic", system-ui, sans-serif'
)
MONO_STACK = '"JetBrains Mono", "D2Coding", ui-monospace, "Cascadia Mono", Consolas, monospace'
CONTENT_WIDTH_PX = 760
STREAMLIT_HEADER_REM = (
    3.75  # Streamlit(Cloud 포함) 상단 메뉴 줄 높이. 본문 위 여백은 이보다 커야 제목이 안 가려진다
)
WCAG_TEXT_MIN = 4.5  # 본문 글자 대비 기준 (WCAG AA)

# 글자가 실제로 놓이는 (글자색, 배경색) 조합. 테스트가 모두 4.5:1을 넘는지 본다.
TEXT_PAIRS = [
    ("ink", "bg"),
    ("ink", "surface"),
    ("ink", "rose_tint"),
    ("ink", "band"),
    ("ink", "panel"),
    ("ink", "inset"),
    ("muted", "band"),
    ("muted", "panel"),
    ("muted", "inset"),
    ("rose", "band"),
    ("rose", "panel"),
    ("amber", "panel"),
    ("gray", "panel"),
    ("gray", "inset"),
    ("muted", "bg"),
    ("muted", "surface"),
    ("rose", "bg"),
    ("rose", "surface"),
    ("rose", "rose_tint"),
    ("crimson", "bg"),
    ("crimson", "surface"),
    ("crimson", "rose_tint"),
    ("limit", "bg"),
    ("limit", "surface"),
    ("limit", "rose_tint"),
    ("amber", "bg"),
    ("amber", "surface"),
    ("amber", "rose_tint"),
    ("gray", "bg"),
    ("gray", "surface"),
]
# 글자가 아닌 장식(밑줄·윗선)과 그 배경. 테스트가 3:1(WCAG 비텍스트 대비)을 넘는지 본다.
NON_TEXT_PAIRS = [
    ("rose_bright", "bg"),
    ("rose_bright", "surface"),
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
