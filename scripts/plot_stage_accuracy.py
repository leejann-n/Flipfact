# ruff: noqa: E501
"""Phase 02 포트폴리오 그림: 단계별(exact → +fuzzy → +embedding) test 정확도 막대그래프.

`docs/assets/02_stage_accuracy.png`를 만든다. **test를 다시 돌리지 않는다.** 수치는 2026-12-16에
한 번 실행해 확정한 값(커밋 7a8eded, `data/eval/test_runs.csv`, `docs/PROGRESS.md` 세션 로그)을 아래 상수로 옮긴 것이다.
실제 평가셋과 합성 스트레스는 한 그림에 있어도 패널을 나누고 합치지 않는다 (ADR-008).

색: 단계는 누적되는 순서형이라 한 색(파랑) 3단계 ordinal 램프를 쓴다. dataviz 스킬의 검증 스크립트로
`#84b9f3,#338ced,#1757ac`를 흰 배경에서 `--ordinal` 검사해 통과했다.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import PathPatch  # noqa: E402
from matplotlib.path import Path as MplPath  # noqa: E402

OUTPUT = Path("docs/assets/02_stage_accuracy.png")

STAGES = ("exact", "+ fuzzy", "+ embedding")
STAGE_COLORS = ("#84b9f3", "#338ced", "#1757ac")  # ordinal 램프 250 / 400 / 550~600

# 실제 평가셋 test: (맞음, 전체). 채점 632행, 제외 13행 (parse_error 12 + ambiguous 1).
REAL_TEST = ((629, 632), (631, 632), (631, 632))

# 합성 스트레스 test (유형별 100건): (exact, +fuzzy, +embedding) 정확도 %, (한글 설명)
STRESS_TEST: tuple[tuple[str, str, tuple[float, float, float]], ...] = (
    ("legacy_spelling", "구명칭 표기", (6, 93, 93)),
    ("typo_ko", "한글 오탈자", (0, 100, 100)),
    ("typo_en", "영문 오탈자", (0, 100, 100)),
    ("combined", "오탈자 + 띄어쓰기", (0, 97, 97)),
    ("word_order", "영문 단어 순서", (0, 8, 95)),
    ("control", "변형 없음", (100, 100, 100)),
    ("case", "대소문자", (100, 100, 100)),
    ("spacing", "띄어쓰기", (100, 100, 100)),
    ("hyphen", "하이픈", (100, 100, 100)),
    ("english_inci", "영문 INCI", (100, 100, 100)),
    ("unrelated", "없는 성분 (정답=매칭 없음)", (100, 100, 100)),
)

# 색·글자 (palette.md의 chrome 값, 밝은 배경)
SURFACE = "#ffffff"
INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
FONTS = ["Malgun Gothic", "AppleGothic", "NanumGothic", "DejaVu Sans"]

# 화면 px 규격을 dpi 150 출력 px로 환산 (1 css px = 1.5625 → 1.5로 둔다)
DPI = 150
S = 1.5
BAR = 12 * S  # 막대 두께 (24 css px 이하)
GAP = 2 * S  # 막대 사이 표면 간격
RADIUS = 4 * S  # 데이터 끝 둥근 모서리
WIDTH = 1500
PLOT_X0, PLOT_X1 = 330, 1380  # 0% ~ 100%
GROUP = 3 * BAR + 2 * GAP
PITCH = GROUP + 26


def x_of(percent: float) -> float:
    return PLOT_X0 + (PLOT_X1 - PLOT_X0) * percent / 100


def rounded_bar(ax, x0: float, x1: float, y0: float, y1: float, color: str) -> None:
    """기준선 쪽은 직각, 데이터 끝만 둥근 가로 막대. 길이가 0이면 그리지 않는다."""
    if x1 - x0 < 1:
        return
    r = min(RADIUS, x1 - x0, (y1 - y0) / 2)
    verts = [
        (x0, y0), (x1 - r, y0), (x1, y0), (x1, y0 + r), (x1, y1 - r),
        (x1, y1), (x1 - r, y1), (x0, y1), (x0, y0),
    ]  # fmt: skip
    codes = [
        MplPath.MOVETO, MplPath.LINETO, MplPath.CURVE3, MplPath.CURVE3, MplPath.LINETO,
        MplPath.CURVE3, MplPath.CURVE3, MplPath.LINETO, MplPath.CLOSEPOLY,
    ]  # fmt: skip
    ax.add_patch(PathPatch(MplPath(verts, codes), facecolor=color, edgecolor="none", lw=0))


def draw_axis(ax, top: float, bottom: float) -> float:
    """세로 격자 + 퍼센트 눈금. 눈금 글자 밑의 y를 돌려준다."""
    for tick in (0, 25, 50, 75, 100):
        x = x_of(tick)
        ax.plot(
            [x, x],
            [top, bottom],
            color=AXIS if tick == 0 else GRID,
            lw=0.7 if tick else 1.0,
            zorder=0,
        )
        ax.text(x, bottom + 22, f"{tick}%", ha="center", va="top", fontsize=8.5, color=INK_2)
    return bottom + 46


def draw_group(ax, y: float, values: list[float], labels: list[str | None]) -> None:
    for i, (value, color, label) in enumerate(zip(values, STAGE_COLORS, labels, strict=True)):
        top = y + i * (BAR + GAP)
        rounded_bar(ax, x_of(0), x_of(value), top, top + BAR, color)
        if label is not None:
            ax.text(
                max(x_of(value), x_of(0)) + 9,
                top + BAR / 2,
                label,
                ha="left",
                va="center",
                fontsize=8.5,
                color=INK,
            )


def row_label(ax, y_center: float, title: str, sub: str) -> None:
    x = PLOT_X0 - 18
    ax.text(x, y_center - 9, title, ha="right", va="center", fontsize=9.5, color=INK)
    ax.text(x, y_center + 11, sub, ha="right", va="center", fontsize=8, color=INK_2)


def change_labels(values: tuple[float, float, float]) -> list[str | None]:
    """앞 단계와 값이 달라질 때만 표기한다 (모든 막대에 숫자를 달지 않는다)."""
    out: list[str | None] = []
    for i, v in enumerate(values):
        out.append(f"{v:g}%" if i == 0 or v != values[i - 1] else None)
    return out


def main() -> None:
    available = {f.name for f in font_manager.fontManager.ttflist}
    plt.rcParams["font.family"] = next((f for f in FONTS if f in available), "DejaVu Sans")
    plt.rcParams["axes.unicode_minus"] = False
    n_rows = len(STRESS_TEST)
    real_top = 300
    real_bottom = real_top + GROUP + 36
    stress_head = real_bottom + 140
    stress_top = stress_head + 84
    stress_bottom = stress_top + n_rows * PITCH
    height = int(stress_bottom + 170)

    fig = plt.figure(figsize=(WIDTH / DPI, height / DPI), dpi=DPI, facecolor=SURFACE)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, WIDTH)
    ax.set_ylim(height, 0)
    ax.axis("off")

    ax.text(
        60,
        62,
        "성분 정규화 정확도: 단계별 (test, 한 번 실행)",
        fontsize=16,
        fontweight="bold",
        color=INK,
        va="center",
    )
    ax.text(
        60,
        104,
        "막대는 누적 파이프라인이다: exact → + fuzzy → + embedding. 실제 평가셋과 합성 스트레스는 합치지 않는다 (ADR-008).",
        fontsize=9.5,
        color=INK_2,
        va="center",
    )
    ax.text(
        60,
        128,
        "임계값은 dev로만 정해 고정했다 (fuzzy ratio_jamo 82, multilingual-e5-small 0.92). 커밋 7a8eded.",
        fontsize=9.5,
        color=INK_2,
        va="center",
    )

    legend_x = 60
    for name, color in zip(STAGES, STAGE_COLORS, strict=True):
        rounded_bar(ax, legend_x, legend_x + 30, 168, 168 + 14, color)
        ax.text(legend_x + 40, 175, name, fontsize=9.5, color=INK, va="center")
        legend_x += 40 + 14 * len(name) + 36

    # 패널 1: 실제 평가셋
    ax.text(
        60,
        real_top - 44,
        "실제 평가셋 test: 632행 채점 (제외 13행), 한국어 + 영문",
        fontsize=11,
        fontweight="bold",
        color=INK,
        va="center",
    )
    real_pct = [100 * k / n for k, n in REAL_TEST]
    sub = " · ".join(f"{k}/{n}" for k, n in REAL_TEST)
    row_label(ax, real_top + GROUP / 2, "전체", sub)
    draw_group(ax, real_top, real_pct, [f"{p:.1f}%" for p in real_pct])
    after_real = draw_axis(ax, real_top - 10, real_bottom - 12)
    ax.text(
        60,
        after_real + 24,
        "fuzzy가 실제 test에서 한 일은 한 토큰의 반복(+3행)과 오연결 1건(-1행)이고, embedding은 결정한 건이 0건이다.",
        fontsize=9,
        color=INK_2,
        va="center",
    )

    # 패널 2: 합성 스트레스
    ax.text(
        60,
        stress_head,
        "합성 스트레스 test: 유형별 100건, 총 1,100건 (실제 오류 분포가 아니다)",
        fontsize=11,
        fontweight="bold",
        color=INK,
        va="center",
    )
    ax.text(
        60,
        stress_head + 24,
        "값은 앞 단계와 달라질 때만 표기했다. 표기가 없는 막대는 바로 앞 막대와 같은 값이다.",
        fontsize=9,
        color=INK_2,
        va="center",
    )
    for i, (key, gloss, values) in enumerate(STRESS_TEST):
        y = stress_top + i * PITCH
        row_label(ax, y + GROUP / 2, key, gloss)
        draw_group(ax, y, list(values), change_labels(values))
    foot = draw_axis(ax, stress_top - 10, stress_bottom - 14)

    notes = (
        "한계: 실제 평가셋은 exact만으로 99.5%라 fuzzy·embedding의 기여가 거의 보이지 않는다. 두 단계의 역할은 스트레스에서만 보이고,",
        "스트레스는 변형 규칙을 내가 정한 합성 데이터라 실제 정확도의 예측치가 아니다. 아모레퍼시픽 계열 제품이 test 행의 83%를 차지한다.",
        "출처: docs/PROGRESS.md 2026-12-16 세션 로그, data/eval/test_runs.csv",
    )
    for i, line in enumerate(notes):
        ax.text(60, foot + 30 + i * 24, line, fontsize=8.5, color=INK_2, va="center")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT, dpi=DPI, facecolor=SURFACE)
    print(f"saved {OUTPUT} ({WIDTH}x{height}px)")


if __name__ == "__main__":
    main()
