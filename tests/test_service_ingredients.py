"""성분 상세 조회(GET /ingredients/{id}의 바탕) 테스트. 임시 sqlite와 가짜 규칙만 쓴다."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from fakes_agent import RULES
from flipfact.ingest.db import SCHEMA
from flipfact.regulation.checker import RuleChecker
from flipfact.service.ingredients import SqliteIngredientReader


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "t.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.execute(
        "insert into ingredients values (?,?,?,?,?,?,?)",
        (
            "i1",
            "페녹시에탄올",
            "Phenoxyethanol,Phenoxy Ethanol",
            "122-99-6",
            "방부 목적의 원료",
            0,
            "[]",
        ),
    )
    conn.execute(
        "insert into ingredients values (?,?,?,?,?,?,?)",
        ("i2", "정제수", "Water", None, None, 0, "[]"),
    )
    conn.execute("insert into ingredient_cas values ('i1', '122-99-6')")
    conn.execute("insert into ingredient_aliases values ('i1', '2-페녹시에탄올')")
    for key, value in [("snapshot", "20261215"), ("notice_no", "고시 제2026-19호"),
                       ("effective_date", "2026-03-18"), ("ingredients", "2")]:  # fmt: skip
        conn.execute("insert into build_meta values (?, ?)", (key, value))
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def reader(db_path: Path) -> SqliteIngredientReader:
    checker = RuleChecker(RULES, master_names={"i1": "페녹시에탄올", "i2": "정제수"})
    return SqliteIngredientReader(db_path, checker)


def test_detail_has_master_fields_and_the_regulation_with_its_source(
    reader: SqliteIngredientReader,
) -> None:
    detail = reader.get("i1")

    assert detail is not None
    assert (detail.id, detail.name_ko) == ("i1", "페녹시에탄올")
    assert detail.name_inci == ["Phenoxyethanol", "Phenoxy Ethanol"]
    assert detail.cas == ["122-99-6"] and detail.aliases == ["2-페녹시에탄올"]
    assert detail.origin_definition == "방부 목적의 원료"
    [violation] = detail.regulation
    assert violation.source_id == "고시 별표 2 #1" and violation.limit_raw == "1.0%"


def test_ingredient_without_a_rule_has_an_empty_regulation_list(
    reader: SqliteIngredientReader,
) -> None:
    detail = reader.get("i2")

    assert detail is not None and detail.regulation == [] and detail.cas == []


def test_unknown_id_returns_none(reader: SqliteIngredientReader) -> None:
    assert reader.get("nope") is None


def test_sql_injection_in_the_id_is_just_an_unknown_id(reader: SqliteIngredientReader) -> None:
    assert reader.get("i1' or '1'='1") is None


def test_data_info_comes_from_the_build_record(reader: SqliteIngredientReader) -> None:
    info = reader.data_info()

    assert (info.snapshot, info.notice_no, info.effective_date) == (
        "20261215", "고시 제2026-19호", "2026-03-18",
    )  # fmt: skip
    assert info.ingredients == 2


def test_reader_cannot_write_to_the_database(reader: SqliteIngredientReader, db_path: Path) -> None:
    with pytest.raises(sqlite3.OperationalError):
        reader.connect().execute("delete from ingredients")
