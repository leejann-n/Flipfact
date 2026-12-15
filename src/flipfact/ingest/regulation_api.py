"""식약처 규제정보 API 응답을 이름 단위 레코드로 정리한다. (교차 검증용 데이터)

이 API는 성분명과 "어느 나라에서 금지·제한하는지"만 준다. 배합 한도와 단서 필드가 없다.
실제 데이터(2026-12-15, 7,524행)에서 확인한 사실:
- 나라 목록은 쉼표로 구분한다. 한국 표기는 `한국`이다.
- 같은 이름이 여러 행에 나오고(정제 후 211개 이름), 행마다 나라 목록이나 영문명이 다르다.
  그래서 이름을 키로 나라의 합집합과 영문명 목록을 만든다.
- 이름 끝에 공백이 붙은 행이 있어 정제한 뒤에 묶는다.
"""

import hashlib
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel, Field

from flipfact.config import INGREDIENT_ID_HEX_LENGTH
from flipfact.ingest.ingredients import clean_text

KOREA = "한국"  # API가 쓰는 한국 표기


class RegulationEntry(BaseModel):
    id: str
    name_ko: str
    names_en: list[str] = Field(default_factory=list)
    prohibited_countries: list[str] = Field(default_factory=list)
    limited_countries: list[str] = Field(default_factory=list)
    korea_prohibited: bool = False
    korea_limited: bool = False
    source_row_count: int = 1  # 이 이름으로 합쳐진 원본 행 수


def parse_countries(raw: str | None) -> list[str]:
    """쉼표로 구분된 나라 목록을 정렬된 목록으로. 비어 있으면 빈 목록."""
    if not raw:
        return []
    return sorted({token.strip() for token in raw.split(",") if token.strip()})


def _entry_id(name_ko: str) -> str:
    digest = hashlib.sha256(name_ko.encode("utf-8")).hexdigest()
    return f"regapi_{digest[:INGREDIENT_ID_HEX_LENGTH]}"


def build_regulation_entries(rows: Iterable[Mapping[str, Any]]) -> list[RegulationEntry]:
    """행을 정제한 이름 기준으로 합친다. 이름이 처음 나온 순서를 유지한다."""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        name = clean_text(row.get("INGR_STD_NAME"))
        if name is None:
            raise ValueError(f"규제정보 행에 성분명이 없다: {dict(row)!r}")
        groups.setdefault(name, []).append(row)
    return [_merge(name, group) for name, group in groups.items()]


def _merge(name: str, rows: list[Mapping[str, Any]]) -> RegulationEntry:
    prohibited = {c for r in rows for c in parse_countries(r.get("PROH_NATIONAL"))}
    limited = {c for r in rows for c in parse_countries(r.get("LIMIT_NATIONAL"))}
    names_en: dict[str, None] = {}
    for r in rows:
        english = clean_text(r.get("INGR_ENG_NAME"))
        if english:
            names_en[english] = None
    return RegulationEntry(
        id=_entry_id(name),
        name_ko=name,
        names_en=list(names_en),
        prohibited_countries=sorted(prohibited),
        limited_countries=sorted(limited),
        korea_prohibited=KOREA in prohibited,
        korea_limited=KOREA in limited,
        source_row_count=len(rows),
    )
