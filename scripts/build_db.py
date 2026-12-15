"""원본에서 SQLite DB를 처음부터 만든다.

사용: uv run python scripts/build_db.py [--snapshot YYYYMMDD]
시작할 때 data/raw의 해시를 raw_manifest.csv와 비교하고, 다르면 중단한다(종료 코드 1).
"""

import argparse
import sys

from flipfact.config import DB_PATH, MANIFEST_PATH, RAW_DATA_DIR
from flipfact.ingest.manifest import read_manifest
from flipfact.ingest.pipeline import ManifestMismatchError, build_all, latest_snapshot


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", help="사용할 원본 기준일 (기본: 매니페스트의 최신 날짜)")
    args = parser.parse_args()
    snapshot = args.snapshot or latest_snapshot(read_manifest(MANIFEST_PATH))
    try:
        summary = build_all(RAW_DATA_DIR, MANIFEST_PATH, DB_PATH, snapshot)
    except ManifestMismatchError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"{DB_PATH} 생성 (기준일 {summary.snapshot}, {summary.notice_no})")
    print(f"  성분 {summary.ingredients:,}건")
    print(f"  별표 규정 항목 {summary.regulation_rules:,}건")
    print(f"  규제정보 API 이름 {summary.regulation_api_entries:,}건")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
