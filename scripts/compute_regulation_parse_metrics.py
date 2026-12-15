"""별표 파싱 정확도 지표를 계산해 data/eval/regulation_parse/metrics.json에 쓴다. (ADR-007)

입력: 판정이 채워진 리뷰 시트, known_pre_fix_errors.csv, 두 추출기의 전체 비교.
판정이 비었거나 보류가 있으면 계산하지 않고 멈춘다.
"""

import csv
import json
import sys
from collections import Counter

from flipfact.config import MANIFEST_PATH, RAW_DATA_DIR, REGULATION_PARSE_DIR
from flipfact.eval.annex_compare import summarize
from flipfact.eval.regulation_compare_run import run_comparison
from flipfact.eval.regulation_metrics import Stratum, weighted_accuracy
from flipfact.eval.regulation_review_sheet import KIND_AGREED, KIND_BOUNDARY, KIND_MISMATCH

SHEET = REGULATION_PARSE_DIR / "regulation_parse_review_sheet.csv"
KNOWN = REGULATION_PARSE_DIR / "known_pre_fix_errors.csv"
OUT = REGULATION_PARSE_DIR / "metrics.json"


def read_csv(path):  # noqa: ANN001, ANN201
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def main() -> int:
    rows = read_csv(SHEET)
    pending = [r["항목 id"] for r in rows if r["판정(O/X)"] not in ("O", "X")]
    if pending:
        print(f"판정이 없거나 보류인 행이 {len(pending)}건이다: {pending}", file=sys.stderr)
        return 1
    run = run_comparison(RAW_DATA_DIR, MANIFEST_PATH)
    known_pre_fix = {r["item_id"] for r in read_csv(KNOWN)}

    mismatch = [r for r in rows if r["구분"] == KIND_MISMATCH]
    mismatch_ids = {r["항목 id"] for r in mismatch}
    if not known_pre_fix <= mismatch_ids:
        print(
            "수정 전 오류 항목이 불일치 행에 없다:", known_pre_fix - mismatch_ids, file=sys.stderr
        )
        return 1
    correct_after = sum(r["판정(O/X)"] == "O" for r in mismatch)
    correct_before = sum(
        r["판정(O/X)"] == "O" and r["항목 id"] not in known_pre_fix for r in mismatch
    )

    strata = []
    for annex in (1, 2):
        sample = [r for r in rows if r["구분"] == KIND_AGREED and r["별표"] == str(annex)]
        strata.append(
            Stratum(
                f"일치 별표 {annex}",
                len(run.agreed_ids(annex)),
                len(sample),
                sum(r["판정(O/X)"] == "O" for r in sample),
            )
        )
    boundary = [r for r in rows if r["구분"] == KIND_BOUNDARY]
    strata.append(
        Stratum(
            "쪽 경계 규칙으로 일치",
            len(run.boundary_ids()),
            len(boundary),
            sum(r["판정(O/X)"] == "O" for r in boundary),
        )
    )
    after = weighted_accuracy(len(mismatch), correct_after, strata)
    before = weighted_accuracy(len(mismatch), correct_before, strata)
    agreed = [r for r in rows if r["구분"] == KIND_AGREED]
    agreed_ok = sum(r["판정(O/X)"] == "O" for r in agreed)

    rates = {}
    for label, source in (("규칙 적용 전", run.pairs_before_rule), ("규칙 적용 후", run.pairs)):
        matched = sum(
            summarize(source[a], len(run.hwpx[a]), len(run.pdf[a])).matched for a in (1, 2)
        )
        rates[label] = {"일치": matched, "전체": after.total, "일치율": matched / after.total}
    metrics = {
        "전체 항목": after.total,
        "자동 일치율": rates,
        "불일치 항목": len(mismatch),
        "불일치 원인별": dict(Counter(r["원인"] for r in mismatch)),
        "불일치 판정 O/X": dict(Counter(r["판정(O/X)"] for r in mismatch)),
        "수정 전 HWPX 오류(알려진)": sorted(known_pre_fix),
        "경계 규칙 검증": {
            "표본": len(boundary),
            "맞음": strata[2].correct,
            "모집단": strata[2].population,
        },
        "일치 표본": {
            "표본": len(agreed),
            "맞음": agreed_ok,
            "wilson95": list(wilson_of(agreed_ok, len(agreed))),
            "층별": [
                {
                    "층": s.name,
                    "모집단": s.population,
                    "표본": s.sampled,
                    "맞음": s.correct,
                    "wilson95": list(s.wilson),
                }
                for s in strata
            ],
        },
        "가중 추정 정확도": {
            "보정 전(수정 전 결함 포함)": {
                "점추정": before.point,
                "보수적 하한": before.conservative_lower,
            },
            "보정 후(현재 파서)": {"점추정": after.point, "보수적 하한": after.conservative_lower},
        },
        "판정자": dict(Counter(r["판정자"] for r in rows)),
    }
    OUT.write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


def wilson_of(successes: int, total: int) -> tuple[float, float]:
    from flipfact.eval.metrics import wilson_interval

    return wilson_interval(successes, total)


if __name__ == "__main__":
    raise SystemExit(main())
