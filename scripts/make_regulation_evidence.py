"""리뷰 시트의 각 행에 대해 PDF 쪽을 이미지로 잘라 근거 이미지를 저장한다. (ADR-007)

사용: uv run python scripts/make_regulation_evidence.py
저장: data/eval/regulation_parse/evidence/<항목id>.png. 찾지 못한 행은 목록으로 알려준다.
"""

import csv
import re
import sys

from flipfact.config import MANIFEST_PATH, RAW_DATA_DIR, REGULATION_PARSE_DIR
from flipfact.eval.regulation_evidence import extract_cas, render_entry_image
from flipfact.ingest.manifest import read_manifest
from flipfact.ingest.pipeline import latest_snapshot

SHEET = REGULATION_PARSE_DIR / "regulation_parse_review_sheet.csv"
EVIDENCE_DIR = REGULATION_PARSE_DIR / "evidence"


def pages_of(text: str) -> list[int]:
    numbers = [int(n) for n in re.findall(r"\d+", text)]
    return list(range(numbers[0], numbers[-1] + 1)) if numbers else []


def main() -> int:
    manifest = read_manifest(MANIFEST_PATH)
    snapshot = latest_snapshot(manifest)
    pdfs = {
        annex: RAW_DATA_DIR / r.path
        for r in manifest
        for annex in (1, 2)
        if re.match(rf"^regulation/{snapshot}/\[별표 {annex}\].*\.pdf$", r.path)
    }
    with SHEET.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    failed = []
    for row in rows:
        cas = extract_cas(row["CAS"]) + extract_cas(row["PDF 추출: CAS"])
        problems = render_entry_image(
            pdfs[int(row["별표"])],
            pages_of(row["PDF 쪽수"]),
            row["원문 이름"],
            cas,
            EVIDENCE_DIR / f"{row['항목 id']}.png",
        )
        if problems:
            failed.append((row["항목 id"], problems))
    print(f"{len(rows) - len(failed)}/{len(rows)}건 저장: {EVIDENCE_DIR}")
    for item_id, problems in failed:
        print("  실패", item_id, problems, file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
