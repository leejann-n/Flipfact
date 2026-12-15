"""원료성분정보 API 응답을 정제해서 성분 마스터 레코드로 만든다.

정제 규칙은 2026-12-15 수집분 21,998건을 직접 조사해서 정했다.
- CAS_NO: 줄바꿈+쉼표(`\\r,`)로 여러 값이 붙어 있고, `(DL-)` 같은 주석과 `12/5/85` 같은
  날짜 오염이 섞여 있다.
- INGR_SYNONYM: 쉼표나 줄바꿈으로 구분한다. 슬래시는 구분자가 아니라 이름의 일부다.
- 이름: 앞뒤 공백, 탭, 줄바꿈이 섞인 경우가 있다.

원본 값은 버리지 않는다. 정제로 값이 바뀌었거나 해석하지 못했으면 `flags`에 남긴다.
"""

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel, Field

from flipfact.config import INGREDIENT_ID_HEX_LENGTH

_HTML_BREAK = re.compile(r"<\s*br\s*/?\s*>", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")
# 앞뒤가 숫자나 하이픈이면 더 긴 숫자열의 일부로 보고 제외한다.
_CAS_TOKEN = re.compile(r"(?<![\d-])\d{2,7}-\d{2}-\d(?![\d-])")
# 하이픈처럼 보이는 다른 문자(U+2010~2015, 마이너스 U+2212). NFKC로도 ASCII 하이픈이 되지 않는다.
_UNICODE_HYPHENS = re.compile("[‐-―−]")
# 숫자 사이의 쉼표("2,2-디메칠")는 이름의 일부이므로 자르지 않는다.
_SYNONYM_SEPARATOR = re.compile(r"(?<!\d),|,(?!\d)|[\r\n]+")


def clean_text(value: str | None) -> str | None:
    """NFKC 정규화, HTML 줄바꿈 제거, 연속 공백 한 칸으로. 빈 값은 None."""
    if value is None:
        return None
    text = _HTML_BREAK.sub(" ", unicodedata.normalize("NFKC", value))
    text = _WHITESPACE.sub(" ", text).strip()
    return text or None


def cas_checksum_valid(cas: str) -> bool:
    """CAS 번호의 마지막 자리(검증 숫자)가 맞는지 확인한다."""
    digits = cas.replace("-", "")
    body, check = digits[:-1], int(digits[-1])
    return sum(int(d) * (i + 1) for i, d in enumerate(reversed(body))) % 10 == check


def parse_cas_numbers(raw: str | None) -> list[str]:
    """원본 CAS_NO 문자열에서 CAS 형식 번호만 뽑는다. 순서는 유지하고 중복은 제거한다."""
    if not raw:
        return []
    return list(dict.fromkeys(_CAS_TOKEN.findall(_UNICODE_HYPHENS.sub("-", raw))))


def split_synonyms(raw: str | None, exclude: str | None = None) -> list[str]:
    """이명 문자열을 나눈다. 표준명과 같은 값, 중복은 뺀다."""
    if not raw:
        return []
    result: dict[str, None] = {}
    for part in _SYNONYM_SEPARATOR.split(raw):
        cleaned = clean_text(part)
        if cleaned and cleaned != exclude:
            result[cleaned] = None
    return list(result)


def make_ingredient_id(name_ko: str) -> str:
    """정제한 한글 표준명으로 만든 안정적인 ID. 같은 이름이면 항상 같은 값이다."""
    cleaned = clean_text(name_ko)
    if cleaned is None:
        raise ValueError("성분명이 비어 있다")
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    return f"ing_{digest[:INGREDIENT_ID_HEX_LENGTH]}"


class Ingredient(BaseModel):
    id: str
    name_ko: str
    name_inci: str | None = None
    cas_numbers: list[str] = Field(default_factory=list)
    cas_raw: str | None = None  # 정제 전 원본 (해석 못 한 값을 추적하기 위해 보존)
    origin_definition: str | None = None
    aliases: list[str] = Field(default_factory=list)
    has_composite_notation: bool = False  # 이름에 `/`나 `[`가 있는 복합 표기
    flags: list[str] = Field(default_factory=list)


def clean_ingredient(row: Mapping[str, Any]) -> Ingredient:
    """API 응답 한 건을 `Ingredient`로 정제한다."""
    raw_name = row.get("INGR_KOR_NAME")
    name_ko = clean_text(raw_name)
    if name_ko is None:
        raise ValueError(f"성분명이 비어 있다: {dict(row)!r}")

    flags: list[str] = []
    if raw_name != name_ko:
        flags.append("name_ko_cleaned")

    raw_inci = row.get("INGR_ENG_NAME")
    name_inci = clean_text(raw_inci)
    if raw_inci is not None and raw_inci != name_inci:
        flags.append("name_inci_cleaned")

    cas_raw = row.get("CAS_NO") or None
    cas_numbers = parse_cas_numbers(cas_raw)
    if cas_raw and clean_text(cas_raw) and not cas_numbers:
        flags.append("cas_unparsed")
    if any(not cas_checksum_valid(c) for c in cas_numbers):
        flags.append("cas_checksum_mismatch")

    return Ingredient(
        id=make_ingredient_id(name_ko),
        name_ko=name_ko,
        name_inci=name_inci,
        cas_numbers=cas_numbers,
        cas_raw=cas_raw,
        origin_definition=clean_text(row.get("ORIGIN_MAJOR_KOR_NAME")),
        aliases=split_synonyms(row.get("INGR_SYNONYM"), exclude=name_ko),
        has_composite_notation="/" in name_ko or "[" in name_ko,
        flags=flags,
    )


def build_ingredients(rows: Iterable[Mapping[str, Any]]) -> list[Ingredient]:
    """전체 행을 정제한다. 정제 후 이름이 겹치면 조용히 합치지 않고 에러로 멈춘다."""
    result: list[Ingredient] = []
    seen: dict[str, str] = {}
    for row in rows:
        item = clean_ingredient(row)
        if item.id in seen:
            raise ValueError(f"정제 후 성분명이 중복되었다: {item.name_ko!r} ({seen[item.id]!r})")
        seen[item.id] = item.name_ko
        result.append(item)
    return result
