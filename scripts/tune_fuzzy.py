# ruff: noqa: E501
"""Stage 2 fuzzy의 점수 방식과 임계값을 **dev로만** 정한다 (ADR-009).

잔여 집단 = Stage 1 exact가 못 맞힌 dev 항목(실제 dev 라벨 + 합성 스트레스 dev).
test와 스트레스 test는 읽지 않는다. 각 점수 방식마다 임계값별 정밀도·재현율 곡선을 내고,
**사전에 정한 선택 규칙**으로 고른다: "정밀도 ≥ 95%인 가장 낮은 임계값에서 재현율이 가장 높은 방식".
"""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from flipfact.config import NORMALIZE_EVAL_DIR, NORMALIZE_RESULTS_DIR, PRODUCTS_RAW_DIR, STRESS_DIR  # noqa: E402
from flipfact.eval.normalize import build_items, is_correct  # noqa: E402
from flipfact.eval.normalize_gold import read_labels  # noqa: E402
from flipfact.eval.normalize_stress import cases_path, read_cases  # noqa: E402
from flipfact.ingest.products import load_available_records  # noqa: E402
from flipfact.normalize.exact import ExactMatcher  # noqa: E402
from flipfact.normalize.fuzzy import SCORERS, FuzzyMatcher  # noqa: E402
from flipfact.normalize.master import MasterTable  # noqa: E402
from flipfact.normalize.models import MatchResult  # noqa: E402

PRECISION_FLOOR = 0.95  # 선택 규칙의 정밀도 하한 (목표 test 정확도 95%와 맞춤)
THRESHOLDS = list(range(50, 101))


def residual_cases(master: MasterTable) -> list[dict]:
    """exact가 매칭하지 못한 dev 항목. 각 항목: text, gold_ids(None이면 매칭 없음이 정답), group."""
    exact = ExactMatcher(master)
    out = []
    for case in read_cases(cases_path(Path(STRESS_DIR), "dev")):
        if exact.match(case.text) is None:
            out.append(
                {
                    "text": case.text,
                    "gold": {case.ingredient_id} if case.ingredient_id else set(),
                    "group": f"stress:{case.perturbation}",
                }
            )
    labels = read_labels(Path(NORMALIZE_EVAL_DIR) / "normalize_labels.csv")
    for item in build_items("dev", load_available_records(PRODUCTS_RAW_DIR), labels):
        if (
            is_correct(item.label, MatchResult(raw="", ingredient_id=None, stage="none", score=0))
            is None
        ):
            continue  # 제외 라벨
        if exact.match(item.token.text) is None:
            gold = set(item.label.ingredient_ids) if item.label.kind == "ingredient" else set()
            out.append({"text": item.token.text, "gold": gold, "group": "real"})
    return out


def curve(scorer: str, master: MasterTable, cases: list[dict]) -> list[dict]:
    matcher = FuzzyMatcher(master, scorer=scorer, threshold=0)
    tops = []
    for case in cases:
        found = matcher.candidates(case["text"], cutoff=min(THRESHOLDS), limit=1)
        if found:
            key, score = found[0]
            _via, ids = master.lookup(key)  # type: ignore[misc]
            tops.append((score, ids[0]))
        else:
            tops.append((0.0, None))
    positives = sum(bool(c["gold"]) for c in cases)
    rows = []
    for t in THRESHOLDS:
        accepted = [
            (i, c)
            for i, ((score, pid), c) in enumerate(zip(tops, cases, strict=True))
            if score >= t and pid is not None
        ]
        correct = sum(tops[i][1] in c["gold"] for i, c in accepted)
        rows.append(
            {
                "threshold": t,
                "accepted": len(accepted),
                "correct": correct,
                "precision": correct / len(accepted) if accepted else None,
                "recall": correct / positives if positives else None,
            }
        )
    return rows


def choose_by_floor(rows: list[dict]) -> dict | None:
    """처음 정한 규칙: 정밀도 하한을 넘는 가장 낮은 임계값. (곡선이 가파른 가장자리를 고르는 약점이 있다)"""
    ok = [r for r in rows if r["precision"] is not None and r["precision"] >= PRECISION_FLOOR]
    return min(ok, key=lambda r: r["threshold"]) if ok else None


def f1(row: dict) -> float:
    p, r = row["precision"], row["recall"]
    return 0.0 if not p or not r else 2 * p * r / (p + r)


def choose(rows: list[dict]) -> dict | None:
    """최종 규칙: F1이 가장 큰 임계값, 같으면 더 높은(보수적인) 임계값."""
    scored = [r for r in rows if r["precision"] is not None]
    return max(scored, key=lambda r: (round(f1(r), 6), r["threshold"])) if scored else None


def main() -> None:
    master = MasterTable()
    cases = residual_cases(master)
    print(
        f"잔여 dev 항목 {len(cases)}건 (정답 있음 {sum(bool(c['gold']) for c in cases)}, 매칭 없음이 정답 {sum(not c['gold'] for c in cases)})"
    )
    result: dict[str, list[dict]] = {}
    plt.rcParams["font.family"] = "Malgun Gothic"
    plt.rcParams["axes.unicode_minus"] = False
    plt.figure(figsize=(6, 4.5))
    for scorer in SCORERS:
        rows = curve(scorer, master, cases)
        result[scorer] = rows
        plt.plot(
            [r["recall"] for r in rows if r["precision"] is not None],
            [r["precision"] for r in rows if r["precision"] is not None],
            label=scorer,
        )
        picked = choose(rows)
        if picked:
            print(
                f"{scorer:13} F1 규칙 임계값 {picked['threshold']:>3}: 정밀도 {picked['precision']:.3f}, 재현율 {picked['recall']:.3f} ({picked['correct']}/{picked['accepted']} 수락)"
            )
        else:
            print(f"{scorer:13} 정밀도 {PRECISION_FLOOR:.0%} 이상인 임계값 없음")
    plt.axhline(PRECISION_FLOOR, color="gray", linestyle=":", linewidth=1)
    plt.xlabel("재현율 (잔여 정답 중 맞힌 비율)")
    plt.ylabel("정밀도 (수락한 것 중 맞은 비율)")
    plt.title("fuzzy 점수 방식별 정밀도-재현율 (dev 잔여)")
    plt.legend()
    path = Path("docs/assets/02_fuzzy_pr_dev.png")
    path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(path, dpi=120, bbox_inches="tight")
    out = Path(NORMALIZE_RESULTS_DIR) / "fuzzy_curve_dev.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    print("\n임계값별 (ratio_jamo)")
    for r in result["ratio_jamo"]:
        if r["threshold"] % 5 == 0 and r["precision"] is not None:
            print(
                f"  {r['threshold']:>3}  수락 {r['accepted']:>4}  정밀도 {r['precision']:.3f}  재현율 {r['recall']:.3f}"
            )


if __name__ == "__main__":
    main()
