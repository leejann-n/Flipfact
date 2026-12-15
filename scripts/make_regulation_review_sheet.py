"""별표 파싱 이중 대조 사람 확인 시트를 만든다. (ADR-007)

사용: uv run python scripts/make_regulation_review_sheet.py
- 두 추출기(HWPX 파서, PDF 추출기)를 전체 항목에 대해 비교한다.
- 불일치 전부 + 시드로 뽑은 일치 표본(별표 1·2 각 15건) + 쪽 경계 규칙 검증 5건을 시트로 쓴다.
이미 시트가 있으면 사람이 적은 판정을 지우지 않도록 멈춘다. (`--force`로만 덮어쓴다.)
"""

import argparse
import sys

from flipfact.config import (
    MANIFEST_PATH,
    RAW_DATA_DIR,
    REGULATION_PARSE_DIR,
    REGULATION_REVIEW_AGREED_PER_ANNEX,
    REGULATION_REVIEW_BOUNDARY_SIZE,
    REGULATION_REVIEW_SEED,
)
from flipfact.eval.annex_compare import summarize
from flipfact.eval.regulation_compare_run import run_comparison
from flipfact.eval.regulation_review_sheet import REVIEW_COLUMNS, build_review_rows
from flipfact.eval.regulation_sample import draw_review_sample
from flipfact.eval.regulation_sheet import write_sheet

SHEET_NAME = "regulation_parse_review_sheet.csv"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force", action="store_true", help="기존 시트를 덮어쓴다 (판정이 사라진다)"
    )
    args = parser.parse_args()
    target = REGULATION_PARSE_DIR / SHEET_NAME
    if target.exists() and not args.force:
        print(f"{target}가 이미 있다. 판정을 지우지 않도록 멈춘다.", file=sys.stderr)
        return 1

    try:
        run = run_comparison(RAW_DATA_DIR, MANIFEST_PATH)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    for annex in (1, 2):
        total = len(run.hwpx[annex])
        s = summarize(run.pairs[annex], total, len(run.pdf[annex]))
        print(f"별표 {annex}: 일치 {s.matched}/{total}, 사람 확인 {s.needs_review}행")
    pairs, hwpx, pdf = run.pairs, run.hwpx, run.pdf
    agreed = {annex: run.agreed_ids(annex) for annex in (1, 2)}
    boundary = run.boundary_ids()
    sample = draw_review_sample(
        agreed,
        boundary,
        seed=REGULATION_REVIEW_SEED,
        per_annex=REGULATION_REVIEW_AGREED_PER_ANNEX,
        boundary_size=REGULATION_REVIEW_BOUNDARY_SIZE,
    )
    rows = build_review_rows(pairs, hwpx, pdf, sample)
    write_sheet(rows, target, REVIEW_COLUMNS)
    kinds: dict[str, int] = {}
    for row in rows:
        kinds[row["구분"]] = kinds.get(row["구분"], 0) + 1
    print(f"{target}: {len(rows)}행 (시드 {REGULATION_REVIEW_SEED})")
    for kind, count in kinds.items():
        print(f"  {kind}: {count}행")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
