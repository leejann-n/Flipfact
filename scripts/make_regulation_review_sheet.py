"""별표 파싱 이중 대조 사람 확인 시트를 만든다. (ADR-007)

사용: uv run python scripts/make_regulation_review_sheet.py
- 두 추출기(HWPX 파서, PDF 추출기)를 전체 항목에 대해 비교한다.
- 불일치 전부 + 시드로 뽑은 일치 표본(별표 1·2 각 15건) + 쪽 경계 규칙 검증 5건을 시트로 쓴다.
이미 시트가 있으면 사람이 적은 판정을 지우지 않도록 멈춘다. (`--force`로만 덮어쓴다.)
"""

import argparse
import re
import sys

from flipfact.config import (
    MANIFEST_PATH,
    RAW_DATA_DIR,
    REGULATION_PARSE_DIR,
    REGULATION_REVIEW_AGREED_PER_ANNEX,
    REGULATION_REVIEW_BOUNDARY_SIZE,
    REGULATION_REVIEW_SEED,
)
from flipfact.eval.annex_compare import Pair, compare_annex, summarize
from flipfact.eval.regulation_review_sheet import REVIEW_COLUMNS, build_review_rows
from flipfact.eval.regulation_sample import draw_review_sample
from flipfact.eval.regulation_sheet import write_sheet
from flipfact.ingest.annex_parser import AnnexEntry
from flipfact.ingest.annex_pdf import PdfEntry, extract_annex_entries
from flipfact.ingest.manifest import read_manifest, verify_manifest
from flipfact.ingest.pipeline import latest_snapshot, load_annex_tables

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

    manifest = read_manifest(MANIFEST_PATH)
    report = verify_manifest(RAW_DATA_DIR, manifest)
    if not report.ok:
        print("원본이 매니페스트와 다르다:", report.missing + report.changed, file=sys.stderr)
        return 1
    snapshot = latest_snapshot(manifest)
    tables, _ = load_annex_tables(RAW_DATA_DIR, manifest, snapshot)

    hwpx: dict[int, dict[str, AnnexEntry]] = {}
    pdf: dict[int, dict[int, PdfEntry]] = {}
    pairs: dict[int, list[Pair]] = {}
    for annex in (1, 2):
        hwpx_list = [e for t in tables if t.annex == annex for e in t.entries]
        path = next(
            RAW_DATA_DIR / r.path
            for r in manifest
            if re.match(rf"^regulation/{snapshot}/\[별표 {annex}\].*\.pdf$", r.path)
        )
        pdf_list = extract_annex_entries(path, annex)
        hwpx[annex] = {e.id: e for e in hwpx_list}
        pdf[annex] = {e.seq: e for e in pdf_list}
        pairs[annex] = compare_annex(hwpx_list, pdf_list, annex)
        s = summarize(pairs[annex], len(hwpx_list), len(pdf_list))
        print(f"별표 {annex}: 일치 {s.matched}/{s.hwpx_total}, 사람 확인 {s.needs_review}행")

    agreed = {
        annex: [
            p.hwpx_id for p in ps if p.status == "match" and not p.boundary_merged and p.hwpx_id
        ]
        for annex, ps in pairs.items()
    }
    boundary = [p.hwpx_id for ps in pairs.values() for p in ps if p.boundary_merged and p.hwpx_id]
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
