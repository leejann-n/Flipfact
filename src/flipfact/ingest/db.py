"""가공 결과를 SQLite에 적재한다.

테이블 구성
- ingredients, ingredient_cas, ingredient_aliases: 성분 마스터 (원료성분정보 API)
- regulation_rules, regulation_rule_cas, regulation_rule_names, annex_tables:
  규정 (별표 파싱, 주 데이터)
- regulation_api_entries: 규제정보 API (교차 검증용. 별표와 따로 두어 서로 비교한다)
- build_meta: 어떤 원본으로 만들었는지

같은 입력이면 같은 DB가 나온다. 시각 같은 실행마다 달라지는 값은 넣지 않는다.
"""

import json
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from flipfact.ingest.annex_parser import AnnexSource, AnnexTable
from flipfact.ingest.ingredients import Ingredient
from flipfact.ingest.regulation_api import RegulationEntry

SCHEMA = """
CREATE TABLE ingredients (
    id TEXT PRIMARY KEY,
    name_ko TEXT NOT NULL UNIQUE,
    name_inci TEXT,
    cas_raw TEXT,
    origin_definition TEXT,
    has_composite_notation INTEGER NOT NULL,
    flags TEXT NOT NULL
);
CREATE TABLE ingredient_cas (
    ingredient_id TEXT NOT NULL REFERENCES ingredients(id),
    cas_no TEXT NOT NULL,
    PRIMARY KEY (ingredient_id, cas_no)
);
CREATE INDEX idx_ingredient_cas_no ON ingredient_cas(cas_no);
CREATE TABLE ingredient_aliases (
    ingredient_id TEXT NOT NULL REFERENCES ingredients(id),
    alias TEXT NOT NULL,
    PRIMARY KEY (ingredient_id, alias)
);
CREATE INDEX idx_ingredient_aliases_alias ON ingredient_aliases(alias);

CREATE TABLE annex_tables (
    annex INTEGER NOT NULL,
    category TEXT NOT NULL,           -- 별표 1은 빈 문자열
    heading TEXT,
    notes TEXT NOT NULL,              -- 유의사항 원문 (JSON 목록)
    definitions TEXT NOT NULL,        -- 염류·에스텔류 정의 원문 (JSON)
    footnotes TEXT NOT NULL,          -- 각주 표시 -> 내용 (JSON)
    PRIMARY KEY (annex, category)
);
CREATE TABLE regulation_rules (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL UNIQUE,   -- 리포트의 근거 ID
    law_name TEXT NOT NULL,
    notice_no TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    annex INTEGER NOT NULL,
    category TEXT NOT NULL,
    seq INTEGER NOT NULL,
    name TEXT NOT NULL,
    name_raw TEXT NOT NULL,
    name_lines TEXT NOT NULL,         -- JSON 목록
    footnote_marks TEXT NOT NULL,     -- JSON 목록
    is_new INTEGER NOT NULL,
    limit_raw TEXT,
    limit_percent REAL,               -- 단순 "N%"만 채운다
    note_raw TEXT,
    flags TEXT NOT NULL
);
CREATE INDEX idx_regulation_rules_name ON regulation_rules(name);
CREATE TABLE regulation_rule_cas (
    rule_id TEXT NOT NULL REFERENCES regulation_rules(id),
    cas_no TEXT NOT NULL,
    PRIMARY KEY (rule_id, cas_no)
);
CREATE INDEX idx_regulation_rule_cas_no ON regulation_rule_cas(cas_no);
CREATE TABLE regulation_rule_names (
    rule_id TEXT NOT NULL REFERENCES regulation_rules(id),
    kind TEXT NOT NULL CHECK (kind IN ('name_line', 'chemical_name')),
    name TEXT NOT NULL,
    PRIMARY KEY (rule_id, kind, name)
);

CREATE TABLE regulation_api_entries (
    id TEXT PRIMARY KEY,
    name_ko TEXT NOT NULL UNIQUE,
    names_en TEXT NOT NULL,           -- JSON 목록
    prohibited_countries TEXT NOT NULL,
    limited_countries TEXT NOT NULL,
    korea_prohibited INTEGER NOT NULL,
    korea_limited INTEGER NOT NULL,
    source_row_count INTEGER NOT NULL
);

CREATE TABLE build_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _insert(conn: sqlite3.Connection, table: str, rows: Iterable[dict[str, Any]]) -> None:
    """컬럼 이름으로 삽입한다. (`?`의 개수와 컬럼 순서를 손으로 맞추다 틀리는 일을 막는다.)"""
    batch = list(rows)
    if not batch:
        return
    columns = list(batch[0])
    placeholders = ", ".join(f":{c}" for c in columns)
    conn.executemany(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})", batch)


def write_database(
    db_path: Path,
    *,
    ingredients: Sequence[Ingredient],
    annex_tables: Sequence[AnnexTable],
    regulation_entries: Sequence[RegulationEntry],
    source: AnnexSource,
    meta: dict[str, str],
) -> None:
    """DB 파일을 처음부터 새로 만든다. 같은 이름의 파일이 있으면 지운다."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.unlink(missing_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA)
        with conn:
            _write_ingredients(conn, ingredients)
            _write_annex(conn, annex_tables, source)
            _write_regulation_api(conn, regulation_entries)
            _insert(conn, "build_meta", ({"key": k, "value": v} for k, v in sorted(meta.items())))
        conn.execute("VACUUM")
    finally:
        conn.close()


def _write_ingredients(conn: sqlite3.Connection, ingredients: Sequence[Ingredient]) -> None:
    _insert(
        conn,
        "ingredients",
        (
            {
                "id": i.id,
                "name_ko": i.name_ko,
                "name_inci": i.name_inci,
                "cas_raw": i.cas_raw,
                "origin_definition": i.origin_definition,
                "has_composite_notation": int(i.has_composite_notation),
                "flags": _json(i.flags),
            }
            for i in ingredients
        ),
    )
    _insert(
        conn,
        "ingredient_cas",
        ({"ingredient_id": i.id, "cas_no": c} for i in ingredients for c in i.cas_numbers),
    )
    _insert(
        conn,
        "ingredient_aliases",
        ({"ingredient_id": i.id, "alias": a} for i in ingredients for a in i.aliases),
    )


def _write_annex(
    conn: sqlite3.Connection, tables: Sequence[AnnexTable], source: AnnexSource
) -> None:
    _insert(
        conn,
        "annex_tables",
        (
            {
                "annex": t.annex,
                "category": t.category or "",
                "heading": t.heading,
                "notes": _json(t.notes),
                "definitions": _json(t.definitions),
                "footnotes": _json(t.footnotes),
            }
            for t in tables
        ),
    )
    entries = [e for t in tables for e in t.entries]
    _insert(
        conn,
        "regulation_rules",
        (
            {
                "id": e.id,
                "source_id": e.source_id,
                "law_name": source.law_name,
                "notice_no": source.notice_no,
                "effective_date": source.effective_date.isoformat(),
                "annex": e.annex,
                "category": e.category or "",
                "seq": e.seq,
                "name": e.name,
                "name_raw": e.name_raw,
                "name_lines": _json(e.name_lines),
                "footnote_marks": _json(e.footnote_marks),
                "is_new": int(e.is_new),
                "limit_raw": e.limit_raw,
                "limit_percent": e.limit_percent,
                "note_raw": e.note_raw,
                "flags": _json(e.flags),
            }
            for e in entries
        ),
    )
    _insert(
        conn,
        "regulation_rule_cas",
        ({"rule_id": e.id, "cas_no": c} for e in entries for c in e.cas_numbers),
    )
    names = (
        {"rule_id": e.id, "kind": kind, "name": name}
        for e in entries
        for kind, values in (("name_line", e.name_lines), ("chemical_name", e.chemical_names))
        for name in dict.fromkeys(values)
    )
    _insert(conn, "regulation_rule_names", names)


def _write_regulation_api(conn: sqlite3.Connection, entries: Sequence[RegulationEntry]) -> None:
    _insert(
        conn,
        "regulation_api_entries",
        (
            {
                "id": e.id,
                "name_ko": e.name_ko,
                "names_en": _json(e.names_en),
                "prohibited_countries": _json(e.prohibited_countries),
                "limited_countries": _json(e.limited_countries),
                "korea_prohibited": int(e.korea_prohibited),
                "korea_limited": int(e.korea_limited),
                "source_row_count": e.source_row_count,
            }
            for e in entries
        ),
    )
