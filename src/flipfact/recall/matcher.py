"""품목명으로 회수·판매중지 이력의 후보를 찾는다. LLM을 쓰지 않는다 (ADR-049).

데이터에 성분도 제품 코드도 없어 이름 문자열만 비교한다. 그래서 결과는 "같은 이름일 수 있는
이력"이며, 회수 대상이라는 판정도 안전하다는 판정도 아니다.
"""

import re
import unicodedata
from collections.abc import Sequence
from datetime import date

from pydantic import BaseModel
from rapidfuzz import fuzz

from flipfact import config
from flipfact.ingest.recalls import RecallRecord

NO_HISTORY_NOTE = (
    "이력이 없다는 것은 안전하다는 뜻이 아닙니다. 공개 기간이 지난 이력은 여기에 없고, "
    "이름이 다르게 적혀 있거나 일부만 넣으면 찾지 못할 수 있습니다."
)
UNSEARCHABLE_NOTE = (
    "비교할 수 있는 글자(한글·영문·숫자)가 없어 조회하지 못했습니다. "
    "포장에 적힌 제품 이름을 넣어 주세요."
)
_VOLUME = re.compile(r"\d+(?:\.\d+)?\s*(?:ml|mg|kg|g|l|매)(?![a-z가-힣])")
_NOT_NAME = re.compile(r"[^0-9a-z가-힣]")


class RecallCandidate(BaseModel):
    record: RecallRecord
    score: float  # 0~100. 이름의 자모 분해 비율


class RecallResult(BaseModel):
    query: str
    snapshot: str  # 데이터 수집일 (YYYYMMDD)
    candidates: list[RecallCandidate]
    message: str


def name_key(text: str) -> str:
    """비교용 열쇠: 용량·띄어쓰기·기호·대소문자를 지운다. 색 번호 같은 숫자는 남긴다."""
    lowered = unicodedata.normalize("NFKC", text).lower()
    return _NOT_NAME.sub("", _VOLUME.sub("", lowered))


def _score(query: str, record: RecallRecord) -> float:
    name, company = name_key(record.item_name), name_key(record.company)
    variants = [query]
    if company and query.startswith(company) and len(query) > len(company):
        variants.append(query[len(company) :])  # 사용자가 업체명을 앞에 붙여 쓴 경우
    jamo = unicodedata.normalize("NFD", name)
    return max(fuzz.ratio(unicodedata.normalize("NFD", v), jamo) for v in variants)


def check_recall(
    query: str,
    records: Sequence[RecallRecord],
    *,
    snapshot: str,
    today: date,
    threshold: float = config.RECALL_MATCH_THRESHOLD,
) -> RecallResult:
    """공개 기간이 남은 이력에서 이름이 비슷한 것을 점수가 높은 순으로 돌려준다."""
    key = name_key(query)
    limit = today.strftime("%Y%m%d")
    scored = [
        RecallCandidate(record=r, score=_score(key, r))
        for r in records
        if key and r.open_end_date >= limit
    ]
    candidates = sorted(
        (c for c in scored if c.score >= threshold),
        key=lambda c: (-c.score, c.record.source_id),
    )
    basis = f"{snapshot[:4]}-{snapshot[4:6]}-{snapshot[6:]} 수집 자료"
    if not key:  # 비교할 글자가 없으면 "찾지 못했다"고 하면 조회한 것처럼 읽힌다
        return RecallResult(
            query=query, snapshot=snapshot, candidates=[], message=UNSEARCHABLE_NOTE
        )
    head = (
        f"같은 이름일 수 있는 이력이 {len(candidates)}건 있습니다({basis}). "
        "업체명·제조번호를 제품과 비교해 확인하세요."
        if candidates
        else f"같은 이름의 이력을 찾지 못했습니다({basis})."
    )
    return RecallResult(
        query=query,
        snapshot=snapshot,
        candidates=candidates,
        message=f"{head} {NO_HISTORY_NOTE}",
    )
