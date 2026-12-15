"""이중 대조 확인 시트 테스트."""

import csv
from pathlib import Path

from flipfact.eval.annex_compare import compare_annex
from flipfact.eval.regulation_review_sheet import (
    BLOCK_LABEL,
    KIND_AGREED,
    KIND_BOUNDARY,
    KIND_MISMATCH,
    REVIEW_COLUMNS,
    build_review_rows,
)
from flipfact.eval.regulation_sheet import write_sheet
from flipfact.ingest.annex_parser import AnnexEntry
from flipfact.ingest.annex_pdf import PdfEntry


def h(seq: int, name: str, **kw: object) -> AnnexEntry:
    base: dict[str, object] = {
        "id": f"a2-보존제-{seq:04d}",
        "source_id": "x",
        "annex": 2,
        "category": "보존제",
        "seq": seq,
        "name_raw": name,
        "name": name,
        "name_lines": [name],
        "cas_raw": [],
        "chemical_names": [],
    }
    return AnnexEntry(**{**base, **kw})  # type: ignore[arg-type]


def p(seq: int, name: str, **kw: object) -> PdfEntry:
    return PdfEntry(**{"annex": 2, "seq": seq, "page": 1, **{"name": name, **kw}})  # type: ignore[arg-type]


def build(hwpx: list[AnnexEntry], pdf: list[PdfEntry], sample: dict[str, list[str]]):
    pairs = compare_annex(hwpx, pdf, 2)
    return build_review_rows(
        {2: pairs},
        {2: {e.id: e for e in hwpx}},
        {2: {e.seq: e for e in pdf}},
        sample,
    )


def test_columns_contain_the_requested_ones_in_order() -> None:
    assert REVIEW_COLUMNS[:3] == ("항목 id", "별표", "분류")
    assert "PDF 쪽수" in REVIEW_COLUMNS and "판정(O/X)" in REVIEW_COLUMNS
    assert REVIEW_COLUMNS[-5:] == ("판정(O/X)", "판정자", "오류 유형", "원인", "메모")
    assert len(set(REVIEW_COLUMNS)) == len(REVIEW_COLUMNS)


def test_matching_entries_without_sample_make_no_rows() -> None:
    assert build([h(1, "가")], [p(1, "가")], {}) == []


def test_field_diff_row_shows_both_sides_and_the_fields() -> None:
    rows = build(
        [h(1, "가", limit_raw="SO2로 1%")],
        [p(1, "가", limit="SO 로 1% 2", page=3)],
        {},
    )

    assert len(rows) == 1
    row = rows[0]
    assert (row["구분"], row["불일치 필드"], row["PDF 쪽수"]) == (KIND_MISMATCH, "한도", "3")
    assert row["한도"] == "SO2로 1%"
    assert row["PDF 추출: 한도"] == "SO 로 1% 2"
    assert row["판정(O/X)"] == row["판정자"] == row["오류 유형"] == row["원인"] == row["메모"] == ""


def test_split_block_becomes_one_row_with_page_range_and_residual_diffs() -> None:
    """쪽 경계 쪼개짐에 값 차이가 겹친 경우(a2-기타-0030 모양)는 한 행으로 보여준다."""
    hwpx = [h(1, "앞"), h(2, "무기설파이트류", limit_raw="SO2로", cas_raw=["1-1-1"]), h(3, "뒤")]
    pdf = [
        p(1, "앞"),
        p(2, "무기설파이", page=31, limit="SO 로", cas=["1-1-1"]),
        p(3, "트류", page=32, starts_at_page_top=True),
        p(4, "뒤"),
    ]

    rows = build(hwpx, pdf, {})

    assert len(rows) == 1
    assert rows[0]["항목 id"] == "a2-보존제-0002"
    assert rows[0]["PDF 쪽수"] == "31-32"
    assert rows[0]["불일치 필드"] == f"{BLOCK_LABEL}, 한도"
    assert rows[0]["PDF 추출: 이름"] == "무기설파이트류"


def test_unpairable_blocks_are_listed_one_sided_without_guessing() -> None:
    rows = build(
        [h(1, "앞"), h(2, "하나"), h(3, "둘"), h(4, "뒤")],
        [p(1, "앞"), p(2, "다른하나"), p(3, "뒤")],
        {},
    )

    assert len(rows) == 3
    assert {r["불일치 필드"] for r in rows} == {"짝 없음"}
    assert any(r["항목 id"].startswith("pdf-a2-") for r in rows)


def test_boundary_and_agreed_samples_follow_mismatches_in_order() -> None:
    hwpx = [
        h(1, "가", limit_raw="1%"),
        h(2, "히드록시벤조모르포린"),
        h(3, "다"),
        h(4, "라"),
    ]
    pdf = [
        p(1, "가", limit="2%"),
        p(2, "히드록시벤조모르포", page=19),
        p(3, "린", page=20, starts_at_page_top=True),
        p(4, "다"),
        p(5, "라"),
    ]
    sample = {
        "경계 규칙 검증": ["a2-보존제-0002"],
        "일치 표본 별표 2": ["a2-보존제-0004", "a2-보존제-0003"],
    }

    rows = build(hwpx, pdf, sample)

    assert [(r["항목 id"], r["구분"]) for r in rows] == [
        ("a2-보존제-0001", KIND_MISMATCH),
        ("a2-보존제-0002", KIND_BOUNDARY),
        ("a2-보존제-0004", KIND_AGREED),
        ("a2-보존제-0003", KIND_AGREED),
    ]
    boundary = rows[1]
    assert boundary["불일치 필드"] == "쪽 경계 규칙으로 일치 처리"
    assert boundary["PDF 쪽수"] == "19-20"
    assert boundary["PDF 추출: 이름"] == "히드록시벤조모르포린"


def test_review_sheet_is_utf8_with_bom_and_reads_back(tmp_path: Path) -> None:
    rows = build([h(1, "가", limit_raw="1%")], [p(1, "가", limit="2%")], {})
    path = tmp_path / "review_sheet.csv"

    write_sheet(rows, path, REVIEW_COLUMNS)

    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        read = list(csv.DictReader(handle))
    assert list(read[0]) == list(REVIEW_COLUMNS)
    assert read[0]["구분"] == KIND_MISMATCH
