# ruff: noqa: E501  (한국어 설명 줄 길이)
"""평가 결과를 README용 마크다운 표와 그래프(PNG)로 만든다. 평가를 다시 돌리지 않는다.

    uv run python -m flipfact.eval.report_md          # docs/assets/05_eval_*

- 값은 게이트 기준선(`baseline.json`, test 집계)에서, 히스토리는 게이트 실행 로그에서 읽는다.
  커밋하지 않은 코드로 돈 실행(dirty)은 히스토리에서 뺀다.
- 95% 구간(Wilson)은 "맞음/전체"가 있는 비율 지표에만 붙인다. MRR 같은 평균 지표에는 붙이지 않는다.
"""

import argparse
import csv
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import matplotlib
from pydantic import BaseModel

from flipfact import config
from flipfact.eval.metrics import wilson_interval

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

# 색·글꼴: dataviz 기준 팔레트의 밝은 면 값 (계열이 하나라 범주색은 1번만 쓴다)
SURFACE, INK, INK_2, GRID, SERIES = "#ffffff", "#1a1a1a", "#666666", "#e6e6e6", "#257de0"
FONTS = ["Malgun Gothic", "AppleGothic", "NanumGothic", "DejaVu Sans"]
DPI = 150
HEADLINE = [  # 히스토리 그래프에 그리는 suite별 대표 지표
    ("normalize", "accuracy"),
    ("rules", "strict_recall"),
    ("retrieval", "hit@1"),
    ("report_fixture", "cases_matching"),
]


class Row(BaseModel):
    suite: str
    split: str
    metric: str
    value: float
    counts: str
    interval: tuple[float, float] | None


# 이 줄부터 아래는 손으로 쓴 절이다. 표를 다시 만들어도 그대로 둔다(baseline에 없는 결과용).
MANUAL_MARKER = "<!-- 직접 쓰는 절: 다시 생성해도 유지 -->"


def table_rows(baseline: dict) -> list[Row]:
    rows = []
    for suite, data in baseline["suites"].items():
        split = baseline["recorded"].get(suite, {}).get("split", "test")
        for metric, value in data["metrics"].items():
            counts = data.get("counts", {}).get(metric, "")
            ratio = re.fullmatch(r"(\d+)/(\d+)", counts)
            interval = wilson_interval(int(ratio[1]), int(ratio[2])) if ratio else None
            rows.append(
                Row(
                    suite=suite,
                    split=split,
                    metric=metric,
                    value=value,
                    counts=counts,
                    interval=interval,
                )
            )
    return rows


def _shown(row: Row) -> str:
    return f"{row.value:.1%}" if row.interval else f"{row.value:.3f}"


def markdown(rows: Sequence[Row]) -> str:
    lines = [
        "| suite | split | 지표 | 값 | 맞음/전체 | 95% 구간 (Wilson) |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        interval = f"{r.interval[0]:.1%}~{r.interval[1]:.1%}" if r.interval else "-"
        lines.append(
            f"| {r.suite} | {r.split} | {r.metric} | {_shown(r)} | {r.counts} | {interval} |"
        )
    return "\n".join(lines)


NOTES = """
읽는 법:
- Wilson 구간은 항목이 서로 독립이라고 가정한다. normalize의 성분은 제품에 묶여 있어 실제 불확실성은 더 클 수 있다.
- rules의 `annex_recall`은 별표에서 뽑은 이름·CAS를 다시 조회한 값이라 독립 검증이 아니다(ADR-014).
- retrieval은 문항이 쉬워 Recall@5는 변별력이 없다(ADR-017). `report_fixture`는 성능이 아니라 평가 케이스의 선언이 지금 분석 결과와 맞는지다.
"""


def history(log: Path, suite: str, metric: str) -> list[tuple[str, float]]:
    if not log.exists():
        return []
    series = []
    with log.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["suite"] != suite or row["dirty"] != "False":
                continue
            value = json.loads(row["metrics"]).get(metric)
            if value is not None:
                series.append((row["commit"], value))
    return series


def _style(axis: plt.Axes) -> None:
    axis.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        axis.spines[side].set_visible(False)
    axis.spines["bottom"].set_color(GRID)
    axis.tick_params(colors=INK_2, length=0, labelsize=8.5)


def plot_intervals(rows: Sequence[Row], path: Path) -> None:
    shown = [r for r in rows if r.interval]
    figure, axis = plt.subplots(figsize=(8, 0.42 * len(shown) + 1.3), dpi=DPI, facecolor=SURFACE)
    _style(axis)
    low = min(r.interval[0] for r in shown)  # type: ignore[index]
    start = max(0.0, int(low * 10) / 10)
    for y, row in enumerate(shown):
        axis.plot(row.interval, [y, y], color=SERIES, lw=2, alpha=0.45, solid_capstyle="round")  # type: ignore[arg-type]
        axis.plot(row.value, y, "o", color=SERIES, ms=8, mec=SURFACE, mew=1.5)
        axis.annotate(
            f"{row.value:.1%}  ({row.counts})",
            (1.0, y),
            xytext=(14, 0),
            textcoords="offset points",
            va="center",
            fontsize=8.5,
            color=INK,
            annotation_clip=False,
        )
    axis.set_yticks(range(len(shown)), [f"{r.suite} · {r.metric}" for r in shown], color=INK)
    axis.invert_yaxis()
    axis.set_xlim(start, 1.005)
    axis.xaxis.set_major_formatter(lambda v, _: f"{v:.0%}")
    axis.grid(axis="x", color=GRID, lw=0.8)
    axis.set_axisbelow(True)
    figure.suptitle(
        "test 집계와 95% 구간 (점: 관측값, 선: Wilson)", x=0.01, ha="left", fontsize=11, color=INK
    )
    figure.subplots_adjust(
        left=0.29,
        right=0.80,
        top=1 - 0.55 / figure.get_figheight(),
        bottom=0.45 / figure.get_figheight(),
    )
    figure.savefig(path, facecolor=SURFACE)
    plt.close(figure)


def plot_history(baseline: dict, log: Path, path: Path) -> None:
    panels = [(s, m, history(log, s, m)) for s, m in HEADLINE]
    panels = [p for p in panels if p[2]]
    figure, axes = plt.subplots(
        max(len(panels), 1),
        1,
        figsize=(8, 1.7 * max(len(panels), 1) + 0.6),
        dpi=DPI,
        facecolor=SURFACE,
        squeeze=False,
    )
    for axis, (suite, metric, series) in zip(axes[:, 0], panels, strict=False):
        _style(axis)
        values = [v for _, v in series]
        base = baseline["suites"].get(suite, {}).get("metrics", {}).get(metric)
        if base is not None:
            axis.axhline(base, color=INK_2, lw=1, ls=(0, (4, 3)))
        axis.plot(
            range(len(series)), values, color=SERIES, lw=2, marker="o", ms=7, mec=SURFACE, mew=1.5
        )
        floor = min(values + ([base] if base is not None else []))
        axis.set_ylim(floor - 0.05, 1.008)
        ticks = [t for t in axis.get_yticks() if floor - 0.05 <= t <= 1.0]  # 100% 넘는 눈금은 없다
        axis.set_yticks(ticks)
        axis.set_xlim(-0.4, max(len(series) - 0.6, 0.6))
        axis.yaxis.set_major_formatter(lambda v, _: f"{v:.0%}")
        axis.grid(axis="y", color=GRID, lw=0.8)
        axis.set_axisbelow(True)
        axis.set_xticks(range(len(series)), [c for c, _ in series], fontsize=7)
        split = baseline["recorded"].get(suite, {}).get("split", "test")
        axis.set_title(
            f"{suite} · {metric} ({split})  최근 {values[-1]:.1%}",
            loc="left",
            fontsize=9.5,
            color=INK,
        )
    if not panels:
        axes[0, 0].text(0.5, 0.5, "실행 기록 없음", ha="center", va="center", color=INK_2)
        axes[0, 0].axis("off")
    figure.suptitle(
        "게이트 실행 히스토리 (점선: 기준선, 가로축: 커밋)",
        x=0.01,
        ha="left",
        fontsize=11,
        color=INK,
    )
    figure.tight_layout()
    figure.savefig(path, facecolor=SURFACE)
    plt.close(figure)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="평가 결과 표·그래프")
    parser.add_argument("--baseline", type=Path, default=config.BASELINE_PATH)
    parser.add_argument("--log", type=Path, default=config.GATE_RUNS_PATH)
    parser.add_argument("--out", type=Path, default=Path("docs/assets"))
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    available = {f.name for f in font_manager.fontManager.ttflist}
    plt.rcParams["font.family"] = next((f for f in FONTS if f in available), "DejaVu Sans")
    plt.rcParams["axes.unicode_minus"] = False
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    rows = table_rows(baseline)
    args.out.mkdir(parents=True, exist_ok=True)
    text = (
        "# 평가 요약\n\n"
        + markdown(rows)
        + "\n"
        + NOTES
        + "\n![구간](05_eval_intervals.png)\n\n![히스토리](05_eval_history.png)\n"
    )
    summary = args.out / "05_eval_summary.md"
    if summary.exists():
        _, marker, manual = summary.read_text(encoding="utf-8").partition(MANUAL_MARKER)
        if marker:
            text += "\n" + marker + manual
    summary.write_text(text, encoding="utf-8", newline="\n")
    plot_intervals(rows, args.out / "05_eval_intervals.png")
    plot_history(baseline, args.log, args.out / "05_eval_history.png")
    print(f"저장: {summary}")


if __name__ == "__main__":
    main()
