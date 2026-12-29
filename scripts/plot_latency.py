# ruff: noqa: E501
"""Phase 11 그림: 노드별 지연(p50/p95)과 노드별 요청당 비용.

`data/eval/latency_full.json`(숫자만)을 읽어 `docs/assets/11_latency.png`, `11_cost.png`를 만든다.
측정을 다시 하지 않는다. p50·p95는 순서가 있는 값이라 한 색(파랑)의 연한 단계와 진한 단계를 쓴다.
"""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

SUMMARY = Path("data/eval/latency_full.json")
ASSETS = Path("docs/assets")
INK, INK_2 = "#191919", "#666666"
P50, P95 = "#5a9fe8", "#1757ac"
NODES = (("draft_report", "설명 쓰기 (LLM)"), ("verify", "근거 검증 (LLM)"), ("retrieve", "지식 검색"),
         ("normalize", "성분명 맞추기"), ("guard", "의료 가드"))  # fmt: skip


def _font() -> None:
    names = {f.name for f in font_manager.fontManager.ttflist}
    for name in ("Malgun Gothic", "NanumGothic", "AppleGothic"):
        if name in names:
            plt.rcParams["font.family"] = name
            break
    plt.rcParams["axes.unicode_minus"] = False


def _axes(height: float, title: str, subtitle: str):  # type: ignore[no-untyped-def]
    fig, ax = plt.subplots(figsize=(8, height), dpi=160)
    for side in ("top", "right", "bottom"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color("#cccccc")
    ax.tick_params(length=0, colors=INK)
    ax.set_xticks([])
    fig.suptitle(title, x=0.02, ha="left", color=INK, fontsize=13)
    ax.set_title(subtitle, loc="left", color=INK_2, fontsize=9)
    return fig, ax


def _seconds(ms: int) -> str:
    return f"{ms / 1000:.1f}초" if ms >= 100 else f"{ms / 1000:.3f}초"


def plot_latency(group: dict, caption: str) -> None:
    nodes = {n["node"]: n for n in group["nodes"]}
    rows = [("요청 전체", group["total_p50"], group["total_p95"])]
    rows += [(label, nodes[key]["p50"], nodes[key]["p95"]) for key, label in NODES]
    fig, ax = _axes(5.2, "분석 1건의 시간: 대부분 LLM 두 노드", caption)
    top = max(r[2] for r in rows)
    for y, (_, p50, p95) in enumerate(rows):
        for offset, value, color in ((-0.19, p50, P50), (0.19, p95, P95)):
            ax.barh(y + offset, value, height=0.34, color=color, label=None)
            ax.text(
                value + top * 0.01, y + offset, _seconds(value), va="center", fontsize=8, color=INK
            )
    ax.set_yticks(range(len(rows)), [r[0] for r in rows])
    ax.invert_yaxis()
    ax.set_xlim(0, top * 1.12)
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=c) for c in (P50, P95)],
              labels=["p50", "p95"], frameon=False, loc="lower right")  # fmt: skip
    fig.tight_layout()
    fig.savefig(ASSETS / "11_latency.png")
    plt.close(fig)


def plot_cost(group: dict, caption: str) -> None:
    nodes = {n["node"]: n for n in group["nodes"]}
    rows = [(label, nodes[key]["cost_mean"]) for key, label in NODES[:2]]
    fig, ax = _axes(2.4, f"분석 1건의 평균 비용 ${group['cost_mean']:.4f}", caption)
    for y, (_, cost) in enumerate(rows):
        ax.barh(y, cost, height=0.55, color=P95)
        ax.text(cost * 1.02, y, f"${cost:.5f}", va="center", fontsize=9, color=INK)
    ax.set_yticks(range(len(rows)), [r[0] for r in rows])
    ax.invert_yaxis()
    ax.set_xlim(0, max(c for _, c in rows) * 1.18)
    fig.tight_layout()
    fig.savefig(ASSETS / "11_cost.png")
    plt.close(fig)


def main() -> None:
    saved = json.loads(SUMMARY.read_text(encoding="utf-8"))
    group = next(g for g in saved["summary"]["groups"] if g["llm_called"])
    caption = (
        f"AI 설명을 켜고 LLM을 부른 {group['n']}건(dev {saved['cases']}건 × {saved['repeats']}회), "
        f"{saved['model']}, 개발 PC, 커밋 {saved['commit']}"
    )
    _font()
    plot_latency(group, caption)
    plot_cost(group, caption)
    print("저장:", ASSETS / "11_latency.png", ASSETS / "11_cost.png")


if __name__ == "__main__":
    main()
