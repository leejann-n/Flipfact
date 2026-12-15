"""원본 → SQLite 전체 파이프라인 테스트 (임시 폴더에 만든 작은 원본으로 오프라인 검증)."""

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from flipfact.ingest.manifest import build_manifest, write_manifest
from flipfact.ingest.pipeline import (
    ManifestMismatchError,
    build_all,
    latest_snapshot,
    load_api_rows,
)
from hwpx_builder import (
    ANNEX1_HEADER,
    ANNEX2_HEADER,
    cell,
    para,
    para_with_table,
    row,
    table,
    write_hwpx,
)

SNAPSHOT = "20261215"
ANNEX1 = f"regulation/{SNAPSHOT}/[별표 1] 사용할 수 없는 원료(규정).hwpx"
ANNEX2 = f"regulation/{SNAPSHOT}/[별표 2] 사용상의 제한이 필요한 원료(규정).hwpx"


def page(items: list[dict[str, object]], total: int, page_no: int = 1) -> str:
    return json.dumps(
        {
            "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
            "body": {"pageNo": page_no, "totalCount": total, "numOfRows": 500, "items": items},
        },
        ensure_ascii=False,
    )


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


INGREDIENT_ROWS: list[dict[str, object]] = [
    {
        "INGR_KOR_NAME": "글리세린",
        "INGR_ENG_NAME": "Glycerin",
        "CAS_NO": "56-81-5",
        "ORIGIN_MAJOR_KOR_NAME": "이 원료는 ...",
        "INGR_SYNONYM": "글리세롤,글리세릴알코올",
    },
    {"INGR_KOR_NAME": "정제수", "INGR_ENG_NAME": "Water", "CAS_NO": "7732-18-5"},
    {"INGR_KOR_NAME": "마누카가지/잎오일", "CAS_NO": "223749-44-8\r,219828-87-2"},
]
REGULATION_ROWS: list[dict[str, object]] = [
    {"INGR_STD_NAME": "글루타랄", "INGR_ENG_NAME": "Glutaral", "PROH_NATIONAL": "EU"},
    {"INGR_STD_NAME": "글루타랄", "INGR_ENG_NAME": "Glutaral", "LIMIT_NATIONAL": "한국"},
]


def make_raw(tmp_path: Path) -> tuple[Path, Path]:
    raw = tmp_path / "raw"
    write(
        raw / f"data_go_kr/{SNAPSHOT}/ingredients/p0001_n500.json",
        page(INGREDIENT_ROWS, len(INGREDIENT_ROWS)),
    )
    write(
        raw / f"data_go_kr/{SNAPSHOT}/regulations/p0001_n500.json",
        page(REGULATION_ROWS, len(REGULATION_ROWS)),
    )
    annex1_body = [
        para("[별표 1]"),
        para_with_table(
            table(
                ANNEX1_HEADER,
                row(cell(0, 1, "갈란타민"), cell(1, 1, "357-70-0"), cell(2, 1, "")),
                row(
                    cell(0, 2, "감광소", row_span=2),
                    cell(1, 2, "3571-88-8"),
                    cell(2, 2, "플라토닌"),
                ),
                row(cell(1, 3, "15763-48-1"), cell(2, 3, "쿼터늄-73")),
            )
        ),
    ]
    annex2_body = [
        para("* 보존제 성분"),
        para_with_table(
            table(
                ANNEX2_HEADER,
                row(
                    cell(0, 1, "글루타랄"),
                    cell(1, 1, "0.1%"),
                    cell(2, 1, "에어로졸에는 사용금지"),
                    cell(3, 1, "111-30-8"),
                    cell(4, 1, ""),
                ),
            )
        ),
        para("3. 에스텔류 : 메칠, 에칠"),
    ]
    (raw / "regulation" / SNAPSHOT).mkdir(parents=True)
    write_hwpx(raw / ANNEX1, *annex1_body)
    write_hwpx(raw / ANNEX2, *annex2_body)
    manifest = tmp_path / "manifest.csv"
    write_manifest(build_manifest(raw), manifest)
    return raw, manifest


def query(db: Path, sql: str) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_build_all_end_to_end(tmp_path: Path) -> None:
    raw, manifest = make_raw(tmp_path)
    db = tmp_path / "out" / "x.sqlite"

    summary = build_all(raw, manifest, db, SNAPSHOT)

    assert summary.ingredients == 3
    assert summary.regulation_rules == 3  # 별표1 2개 + 별표2 1개
    assert summary.regulation_api_entries == 1  # 같은 이름 두 행이 하나로 합쳐진다
    assert summary.notice_no == "식품의약품안전처고시 제2026-19호"
    assert query(db, "SELECT COUNT(*) FROM ingredients") == [(3,)]
    assert query(db, "SELECT alias FROM ingredient_aliases ORDER BY alias") == [
        ("글리세롤",),
        ("글리세릴알코올",),
    ]
    assert query(db, "SELECT cas_no FROM ingredient_cas WHERE cas_no LIKE '2237%'") == [
        ("223749-44-8",)
    ]


def test_regulation_rules_carry_source_and_limits(tmp_path: Path) -> None:
    raw, manifest = make_raw(tmp_path)
    db = tmp_path / "x.sqlite"
    build_all(raw, manifest, db, SNAPSHOT)

    rows = query(
        db,
        "SELECT source_id, notice_no, effective_date, annex, category, limit_raw, limit_percent "
        "FROM regulation_rules WHERE name = '글루타랄'",
    )

    assert rows == [
        (
            "식품의약품안전처고시 제2026-19호 별표 2 보존제 #1",
            "식품의약품안전처고시 제2026-19호",
            "2026-03-18",
            2,
            "보존제",
            "0.1%",
            0.1,
        )
    ]
    assert query(db, "SELECT definitions FROM annex_tables WHERE category = '보존제'") == [
        (json.dumps({"에스텔류": "3. 에스텔류 : 메칠, 에칠"}, ensure_ascii=False),)
    ]
    assert query(db, "SELECT cas_no FROM regulation_rule_cas ORDER BY cas_no")[:2] == [
        ("111-30-8",),
        ("15763-48-1",),
    ]
    assert query(
        db,
        "SELECT kind, name FROM regulation_rule_names WHERE kind = 'chemical_name' ORDER BY name",
    ) == [("chemical_name", "쿼터늄-73"), ("chemical_name", "플라토닌")]


def test_api_entries_table_is_separate_from_annex_rules(tmp_path: Path) -> None:
    raw, manifest = make_raw(tmp_path)
    db = tmp_path / "x.sqlite"
    build_all(raw, manifest, db, SNAPSHOT)

    rows = query(
        db,
        "SELECT name_ko, korea_prohibited, korea_limited, source_row_count "
        "FROM regulation_api_entries",
    )

    assert rows == [("글루타랄", 0, 1, 2)]


def test_foreign_keys_are_consistent(tmp_path: Path) -> None:
    raw, manifest = make_raw(tmp_path)
    db = tmp_path / "x.sqlite"
    build_all(raw, manifest, db, SNAPSHOT)

    assert query(db, "PRAGMA foreign_key_check") == []


def test_same_input_gives_byte_identical_database(tmp_path: Path) -> None:
    raw, manifest = make_raw(tmp_path)
    first, second = tmp_path / "a.sqlite", tmp_path / "b.sqlite"

    build_all(raw, manifest, first, SNAPSHOT)
    build_all(raw, manifest, second, SNAPSHOT)

    assert (
        hashlib.sha256(first.read_bytes()).digest() == hashlib.sha256(second.read_bytes()).digest()
    )


def test_rebuild_replaces_existing_database(tmp_path: Path) -> None:
    raw, manifest = make_raw(tmp_path)
    db = tmp_path / "x.sqlite"
    build_all(raw, manifest, db, SNAPSHOT)

    build_all(raw, manifest, db, SNAPSHOT)

    assert query(db, "SELECT COUNT(*) FROM ingredients") == [(3,)]


# ---- 원본 검증 ----------------------------------------------------------------------------


def test_changed_raw_file_stops_the_build_before_writing(tmp_path: Path) -> None:
    raw, manifest = make_raw(tmp_path)
    write(raw / f"data_go_kr/{SNAPSHOT}/ingredients/p0001_n500.json", page([], 0))
    db = tmp_path / "x.sqlite"

    with pytest.raises(ManifestMismatchError, match="해시 다름"):
        build_all(raw, manifest, db, SNAPSHOT)

    assert not db.exists()


def test_missing_raw_file_stops_the_build(tmp_path: Path) -> None:
    raw, manifest = make_raw(tmp_path)
    (raw / ANNEX2).unlink()

    with pytest.raises(ManifestMismatchError, match="없음"):
        build_all(raw, manifest, tmp_path / "x.sqlite", SNAPSHOT)


def test_duplicate_ingredient_names_stop_the_build(tmp_path: Path) -> None:
    raw, _ = make_raw(tmp_path)
    rows = [{"INGR_KOR_NAME": "글리세린"}, {"INGR_KOR_NAME": " 글리세린\n"}]
    write(raw / f"data_go_kr/{SNAPSHOT}/ingredients/p0001_n500.json", page(rows, 2))
    manifest = tmp_path / "m2.csv"
    write_manifest(build_manifest(raw), manifest)

    with pytest.raises(ValueError, match="글리세린"):
        build_all(raw, manifest, tmp_path / "x.sqlite", SNAPSHOT)


# ---- 로더 ---------------------------------------------------------------------------------


def test_load_api_rows_joins_pages_in_order(tmp_path: Path) -> None:
    folder = tmp_path / f"data_go_kr/{SNAPSHOT}/ingredients"
    write(folder / "p0002_n500.json", page([{"i": 3}], 3, 2))
    write(folder / "p0001_n500.json", page([{"i": 1}, {"i": 2}], 3, 1))

    assert load_api_rows(tmp_path, SNAPSHOT, "ingredients") == [{"i": 1}, {"i": 2}, {"i": 3}]


def test_load_api_rows_detects_missing_page(tmp_path: Path) -> None:
    folder = tmp_path / f"data_go_kr/{SNAPSHOT}/ingredients"
    write(folder / "p0001_n500.json", page([{"i": 1}], 3, 1))

    with pytest.raises(ValueError, match="쪽 누락"):
        load_api_rows(tmp_path, SNAPSHOT, "ingredients")


def test_load_api_rows_without_pages_fails(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_api_rows(tmp_path, SNAPSHOT, "ingredients")


def test_latest_snapshot_picks_newest_date(tmp_path: Path) -> None:
    raw, _ = make_raw(tmp_path)
    write(raw / "data_go_kr/20270101/ingredients/p0001_n500.json", page([], 0))

    assert latest_snapshot(build_manifest(raw)) == "20270101"
