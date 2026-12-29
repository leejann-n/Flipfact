"""Phase 09 그림: 라우터 세 안의 test 혼동 행렬.

`docs/assets/09_router_confusion.png`를 만든다. **test를 다시 돌리지 않는다.** U10에서 저장한
`data/eval/router_test_summary.json`(건수만, 문장 없음)을 읽는다.
색은 크기를 나타내므로 한 색(파랑)의 순차 램프를 쓰고, 값은 칸에 숫자로 적는다.
칸의 진하기는 행(정답) 안의 비율이다. 반복 수가 다른 안끼리도 같은 눈금으로 읽게 하려는 것이다.
"""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

from flipfact import config  # noqa: E402
from flipfact.router.intents import INTENTS  # noqa: E402

OUTPUT = Path("docs/assets/09_router_confusion.png")
ARMS = (
    ("supervisor", "(A) supervisor · 채택"),
    ("single", "(B) 단일 에이전트"),
    ("rules", "(C) 규칙"),
)
SURFACE, INK, INK_2 = "#ffffff", "#191919", "#666666"
RAMP = LinearSegmentedColormap.from_list("blue", [SURFACE, "#84b9f3", "#338ced", "#1757ac"])
DARK_CELL = 0.5  # 이보다 진한 칸은 흰 글자
FONTS = ["Malgun Gothic", "AppleGothic", "NanumGothic", "DejaVu Sans"]


def main() -> None:
    installed = {f.name for f in font_manager.fontManager.ttflist}
    plt.rcParams["font.family"] = [f for f in FONTS if f in installed]
    arms = json.loads(config.ROUTER_TEST_SUMMARY_PATH.read_text(encoding="utf-8"))["arms"]

    figure, axes = plt.subplots(1, 3, figsize=(15, 6.4), dpi=150, sharey=True, layout="constrained")
    for axis, (arm, title) in zip(axes, ARMS, strict=True):
        summary = arms[arm]
        counts = [[summary["confusion"][g].get(p, 0) for p in INTENTS] for g in INTENTS]
        shares = [[n / sum(row) for n in row] for row in counts]
        axis.imshow(shares, cmap=RAMP, vmin=0, vmax=1)
        for y, row in enumerate(counts):
            for x, n in enumerate(row):
                if n:
                    color = SURFACE if shares[y][x] > DARK_CELL else INK
                    axis.text(x, y, str(n), ha="center", va="center", color=color, fontsize=11)
        axis.set_title(f"{title}\n정확도 {summary['accuracy']:.1%}", color=INK, fontsize=12)
        axis.set_xticks(range(len(INTENTS)), INTENTS, rotation=45, ha="right")
        axis.set_yticks(range(len(INTENTS)), INTENTS)
        axis.set_xlabel("예측", color=INK_2)
        axis.tick_params(length=0, colors=INK_2)
        for spine in axis.spines.values():
            spine.set_color("#c2c2c2")
    axes[0].set_ylabel("정답", color=INK_2)
    figure.suptitle(
        "라우터 test 60문장 혼동 행렬 (A·B는 3회 합, C는 1회). 문장은 AI가 작성",
        color=INK,
        fontsize=13,
    )
    figure.savefig(OUTPUT, facecolor=SURFACE)


if __name__ == "__main__":
    main()
