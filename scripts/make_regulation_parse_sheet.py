"""별표 파싱 정확도 대조 시트를 만든다.

사용: uv run python scripts/make_regulation_parse_sheet.py
시드(config.REGULATION_PARSE_SEED)로 표본을 뽑아 data/eval/regulation_parse/ 에 CSV를 쓴다.
이미 시트가 있으면 사람이 적은 판정을 지우지 않도록 멈춘다. (`--force`로만 덮어쓴다.)
"""

import argparse
import re
import sys

from flipfact.config import (
    MANIFEST_PATH,
    RAW_DATA_DIR,
    REGULATION_PARSE_ANNEX1_SIZE,
    REGULATION_PARSE_ANNEX2_SIZE,
    REGULATION_PARSE_DIR,
    REGULATION_PARSE_SEED,
)
from flipfact.eval.regulation_sample import draw_regulation_parse_sample
from flipfact.eval.regulation_sheet import build_sheet_rows, read_pdf_pages, write_sheet
from flipfact.ingest.manifest import read_manifest, verify_manifest
from flipfact.ingest.pipeline import latest_snapshot, load_annex_tables

SHEET_NAME = "regulation_parse_sheet.csv"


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

    entries = {e.id: e for t in tables for e in t.entries}
    annex1 = [e.id for t in tables if t.annex == 1 for e in t.entries]
    annex2 = {t.category or "": [e.id for e in t.entries] for t in tables if t.annex == 2}
    sample = draw_regulation_parse_sample(
        annex1,
        annex2,
        seed=REGULATION_PARSE_SEED,
        annex1_size=REGULATION_PARSE_ANNEX1_SIZE,
        annex2_size=REGULATION_PARSE_ANNEX2_SIZE,
    )

    pdf_pages = {}
    for row in manifest:
        match = re.match(rf"^regulation/{snapshot}/\[별표 ([12])\].*\.pdf$", row.path)
        if match:
            pdf_pages[int(match.group(1))] = read_pdf_pages(RAW_DATA_DIR / row.path)
    chosen = [entries[i] for ids in sample.values() for i in ids]
    write_sheet(build_sheet_rows(chosen, pdf_pages), target)
    print(f"{target}: {len(chosen)}건 (시드 {REGULATION_PARSE_SEED})")
    for stratum, ids in sample.items():
        print(f"  {stratum}: {len(ids)}건")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
