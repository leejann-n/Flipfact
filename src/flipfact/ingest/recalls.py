"""회수·판매중지 원본(15106958)을 정제해 SQLite에 담는다.

- 업체 주소와 사업자번호는 옮기지 않는다(조회에 필요 없다). 원본 응답은 `data/raw`에만 있다.
- 원본에 레코드 id가 없어 내용의 해시로 `source_id`를 만든다. 같은 원본이면 같은 DB가 나온다.
"""

import hashlib
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel

_FIELDS = {
    "company": "ENTP_NAME",
    "item_name": "ITEM_NAME",
    "reason": "DISPS_CONT",
    "command_date": "RECALL_COMMAND_DATE",
    "open_end_date": "OPEN_END_DATE",
    "make_no": "MAKE_NO",
    "note": "ETC",
}
_ID_FIELDS = ("company", "item_name", "command_date", "reason", "make_no")


class RecallRecord(BaseModel):
    source_id: str
    company: str
    item_name: str
    reason: str
    command_date: str  # YYYYMMDD
    open_end_date: str  # YYYYMMDD. 이 날이 지나면 공개가 끝난다
    make_no: str
    note: str


def build_recalls(rows: Iterable[Mapping[str, Any]]) -> list[RecallRecord]:
    """원본 행을 레코드로 바꾼다. 같은 내용은 하나로 하고, 최근 명령이 앞에 오게 정렬한다."""
    records: dict[str, RecallRecord] = {}
    for row in rows:
        values = {name: str(row.get(key) or "").strip() for name, key in _FIELDS.items()}
        joined = "\x1f".join(values[name] for name in _ID_FIELDS)
        source_id = "RC-" + hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]
        records[source_id] = RecallRecord(source_id=source_id, **values)
    ordered = sorted(records.values(), key=lambda r: r.source_id)
    return sorted(ordered, key=lambda r: r.command_date, reverse=True)


def write_recalls(db_path: Path, records: Sequence[RecallRecord], *, snapshot: str) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.unlink(missing_ok=True)
    columns = list(RecallRecord.model_fields)
    conn = sqlite3.connect(db_path)
    try:
        with conn:
            conn.execute(f"CREATE TABLE recalls ({', '.join(columns)})")
            conn.execute("CREATE TABLE recall_meta (snapshot)")
            conn.executemany(
                f"INSERT INTO recalls VALUES ({', '.join('?' * len(columns))})",
                [tuple(r.model_dump()[c] for c in columns) for r in records],
            )
            conn.execute("INSERT INTO recall_meta VALUES (?)", (snapshot,))
    finally:
        conn.close()


def read_recalls(db_path: Path) -> tuple[list[RecallRecord], str]:
    """레코드와 수집일(YYYYMMDD)을 읽는다. 읽기 전용으로 연다."""
    conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        cursor = conn.execute("SELECT * FROM recalls ORDER BY rowid")
        columns = [d[0] for d in cursor.description]
        records = [RecallRecord(**dict(zip(columns, row, strict=True))) for row in cursor]
        (snapshot,) = conn.execute("SELECT snapshot FROM recall_meta").fetchone()
    finally:
        conn.close()
    return records, snapshot
