"""성분 상세 조회와 데이터 기준일. 새 판단을 만들지 않고 기존 마스터·규칙 검사기를 그대로 쓴다.

- `GET /ingredients/{id}`의 바탕이다. 규정은 리포트와 같은 `RuleChecker`가 같은 근거로 낸다.
- DB는 읽기 전용으로 연다(웹 서비스가 데이터를 바꾸지 못하게).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from pydantic import BaseModel

from flipfact.normalize.master import split_inci
from flipfact.normalize.models import MatchResult
from flipfact.regulation.checker import RuleChecker
from flipfact.regulation.models import TokenInput, Violation

SOURCE_NOTE = (
    "식품의약품안전처 화장품 원료성분정보(공공데이터포털)와 「화장품 안전기준 등에 관한 규정」 별표"
)


class IngredientDetail(BaseModel):
    id: str
    name_ko: str
    name_inci: list[str]
    cas: list[str]
    aliases: list[str]
    origin_definition: str | None
    regulation: list[Violation]  # 별표에 해당하는 규칙. 리포트와 같은 근거 형식
    source: str = SOURCE_NOTE


class DataInfo(BaseModel):
    """화면 하단의 데이터 기준일. 빌드 기록에서 읽는다."""

    snapshot: str  # 원료성분정보·규제정보 API 수집일 (YYYYMMDD)
    notice_no: str  # 고시 번호
    effective_date: str  # 고시 시행일
    ingredients: int


class SqliteIngredientReader:
    def __init__(self, db_path: Path, checker: RuleChecker) -> None:
        self._uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
        self._checker = checker

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._uri, uri=True)

    def get(self, ingredient_id: str) -> IngredientDetail | None:
        conn = self.connect()
        try:
            row = conn.execute(
                "select id, name_ko, name_inci, origin_definition from ingredients where id = ?",
                (ingredient_id,),
            ).fetchone()
            if row is None:
                return None
            cas = [
                r[0]
                for r in conn.execute(
                    "select cas_no from ingredient_cas where ingredient_id = ? order by cas_no",
                    (ingredient_id,),
                )
            ]
            aliases = [
                r[0]
                for r in conn.execute(
                    "select alias from ingredient_aliases where ingredient_id = ? order by alias",
                    (ingredient_id,),
                )
            ]
        finally:
            conn.close()
        return IngredientDetail(
            id=row[0],
            name_ko=row[1],
            name_inci=split_inci(row[2]),
            cas=cas,
            aliases=aliases,
            origin_definition=row[3],
            regulation=self._regulation(row[0], row[1]),
        )

    def data_info(self) -> DataInfo:
        conn = self.connect()
        try:
            meta = dict(conn.execute("select key, value from build_meta"))
        finally:
            conn.close()
        return DataInfo(
            snapshot=meta["snapshot"],
            notice_no=meta["notice_no"],
            effective_date=meta["effective_date"],
            ingredients=int(meta["ingredients"]),
        )

    def _regulation(self, ingredient_id: str, name_ko: str) -> list[Violation]:
        match = MatchResult(raw=name_ko, ingredient_id=ingredient_id, stage="exact", score=1.0)
        result = self._checker.check([TokenInput(raw=name_ko, match=match)]).tokens[0]
        return result.violations
