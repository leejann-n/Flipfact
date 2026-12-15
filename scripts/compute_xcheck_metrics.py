"""원인을 적은 표본으로 교차 대조 지표를 계산해 xcheck_metrics.json에 쓴다. (U8)

판정자가 비었거나 원인이 코드표에 없으면 멈춘다.
"""

import csv
import json
import sys
from collections import Counter

from flipfact.config import REGULATION_XCHECK_DIR
from flipfact.eval.metrics import wilson_interval
from flipfact.eval.regulation_xcheck import CAUSES, adjusted_rate

DIRECTIONS = {
    "API(한국)->별표": ("API(한국) -> 별표", "API(한국) -> 별표"),
    "별표->API(한국)": ("별표 -> API (한국 표시 항목)", "별표 -> API (한국 표시 항목)"),
}


def main() -> int:
    summary = json.loads((REGULATION_XCHECK_DIR / "xcheck_summary.json").read_text("utf-8"))
    with (REGULATION_XCHECK_DIR / "residual_sample.csv").open(encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    bad = [r["id"] for r in rows if r["원인"] not in CAUSES or not r["판정자"]]
    if bad:
        print(f"원인이나 판정자가 비었거나 코드표에 없다: {bad[:5]}", file=sys.stderr)
        return 1

    metrics: dict[str, object] = {"판정자": dict(Counter(r["판정자"] for r in rows))}
    for direction, (key, _) in DIRECTIONS.items():
        counts = summary[key]
        total = (
            summary["API 한국 금지·제한 항목 수"]
            if direction.startswith("API")
            else summary["별표 항목 수"]
        )
        matched = total - counts["UNMATCHED"]
        sample = [r["원인"] for r in rows if r["방향"] == direction]
        causes = Counter(sample)
        rate = adjusted_rate(total, matched, sample)
        metrics[direction] = {
            "전체": total,
            "자동 일치": matched,
            "어긋남": counts["UNMATCHED"],
            "일치 단계별": {k: v for k, v in counts.items() if k != "UNMATCHED"},
            "표본 수": len(sample),
            "원인별": {
                cause: {
                    "건수": causes[cause],
                    "wilson95": list(wilson_interval(causes[cause], len(sample))),
                }
                for cause in CAUSES
                if causes[cause]
            },
            "자동 일치율": rate.automatic,
            "조정 일치율": rate.adjusted,
            "조정 일치율 구간": [rate.adjusted_low, rate.adjusted_high],
            "대응 항목이 있는 몫": rate.corresponding_share,
        }
    out = REGULATION_XCHECK_DIR / "xcheck_metrics.json"
    out.write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
