"""공공데이터포털 원본을 받아 `data/raw/data_go_kr/<YYYYMMDD>/<서비스>/`에 저장한다.

사용: uv run python scripts/fetch_data_go_kr.py
같은 날 다시 실행하면 저장된 페이지는 다시 받지 않는다. 인증키는 `.env`의
`DATA_GO_KR_SERVICE_KEY`에서 읽고 출력하지 않는다.
"""

import sys

from flipfact.clients.data_go_kr import INGREDIENTS, REGULATIONS, DataGoKrClient
from flipfact.config import get_settings


def main() -> int:
    key = get_settings().data_go_kr_service_key
    if key is None:
        print("DATA_GO_KR_SERVICE_KEY가 .env에 없다", file=sys.stderr)
        return 1
    with DataGoKrClient(key) as client:
        for service in (INGREDIENTS, REGULATIONS):
            pages = list(client.iter_pages(service))
            rows = sum(len(p.items) for p in pages)
            print(f"{service.name}: {len(pages)}쪽, {rows}행 (totalCount {pages[0].total_count})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
