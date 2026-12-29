"""회수·판매중지 정보를 받아 `data/processed/recalls.sqlite`를 만든다.

사용: uv run python scripts/ingest_recalls.py [--snapshot YYYYMMDD]
`--snapshot`을 주면 이미 받은 원본만 읽고 네트워크를 쓰지 않는다. 무료 API이며 LLM을 쓰지 않는다.
받은 뒤에는 `scripts/raw_manifest.py update`로 해시를 기록한다.
"""

import argparse
import sys
from datetime import date

from flipfact.clients.data_go_kr import RECALLS, DataGoKrClient
from flipfact.config import RAW_DATA_DIR, RECALL_DB_PATH, get_settings
from flipfact.ingest.pipeline import load_api_rows
from flipfact.ingest.recalls import build_recalls, write_recalls


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", help="이미 받은 원본의 날짜(YYYYMMDD)")
    args = parser.parse_args()
    snapshot = args.snapshot
    if snapshot is None:
        key = get_settings().data_go_kr_service_key
        if key is None:
            print("DATA_GO_KR_SERVICE_KEY가 .env에 없다", file=sys.stderr)
            return 1
        today = date.today()
        with DataGoKrClient(key, snapshot_date=today) as client:
            list(client.iter_pages(RECALLS))
        snapshot = today.strftime("%Y%m%d")
    records = build_recalls(load_api_rows(RAW_DATA_DIR, snapshot, RECALLS.name))
    write_recalls(RECALL_DB_PATH, records, snapshot=snapshot)
    print(f"{RECALL_DB_PATH}: {len(records)}건 (수집일 {snapshot})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
