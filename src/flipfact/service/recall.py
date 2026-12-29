"""회수·판매중지 이력 조회. 판정은 `recall.matcher`가 하고 여기서는 데이터와 기준 정보를 묶는다."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path

from pydantic import BaseModel

from flipfact.ingest.recalls import RecallRecord, read_recalls
from flipfact.recall.matcher import RecallResult, check_recall

RECALL_SCOPE = (
    "공개 기간 안의 이력만 담고 있습니다. 이력이 없다는 것은 안전하다는 뜻이 아닙니다. "
    "이름이 다르게 적혀 있으면 찾지 못할 수 있습니다."
)
RECALL_SOURCE = (
    "출처: 식품의약품안전처 화장품 회수·판매중지 정보(공공데이터포털). "
    "수집 시점의 자료이며 실시간이 아닙니다."
)
RECALL_NO_DATA = "회수·판매중지 데이터가 없어 조회할 수 없습니다."


class RecallView(BaseModel):
    available: bool  # 데이터가 있는가
    snapshot: str  # 수집일 (YYYYMMDD)
    total: int  # 수집한 이력 수
    open_count: int  # 그중 공개 기간이 남은 수. 조회는 이 안에서만 한다
    result: RecallResult | None = None  # 이름을 주지 않았으면 없다


class RecallLookup:
    def __init__(
        self,
        records: Sequence[RecallRecord],
        snapshot: str,
        *,
        today: Callable[[], date] = date.today,
    ) -> None:
        self.records = list(records)
        self.snapshot = snapshot
        self.today = today

    def lookup(self, product_name: str) -> RecallView:
        limit = self.today().strftime("%Y%m%d")
        result = None
        if self.records and product_name.strip():
            result = check_recall(
                product_name, self.records, snapshot=self.snapshot, today=self.today()
            )
        return RecallView(
            available=bool(self.records),
            snapshot=self.snapshot,
            total=len(self.records),
            open_count=sum(r.open_end_date >= limit for r in self.records),
            result=result,
        )


def load_recall_lookup(path: Path) -> RecallLookup:
    """DB가 없으면 빈 조회기를 준다(화면은 "데이터 없음"이라고 말한다)."""
    if not path.exists():
        return RecallLookup([], "")
    records, snapshot = read_recalls(path)
    return RecallLookup(records, snapshot)
