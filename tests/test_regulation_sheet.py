"""대조 시트 만들기 테스트."""

import csv
from pathlib import Path

from flipfact.eval.regulation_sheet import (
    COLUMNS,
    build_sheet_rows,
    find_pdf_pages,
    write_sheet,
)
from flipfact.ingest.annex_parser import AnnexEntry


def entry(**overrides: object) -> AnnexEntry:
    base: dict[str, object] = {
        "id": "a2-보존제-0001",
        "source_id": "x",
        "annex": 2,
        "category": "보존제",
        "seq": 1,
        "name_raw": "글루타랄(펜탄-1,5-디알)",
        "name": "글루타랄(펜탄-1,5-디알)",
        "name_lines": ["글루타랄(펜탄-1,5-디알)"],
        "limit_raw": "0.1%",
        "note_raw": "에어로졸에는 사용금지",
        "cas_raw": ["111-30-8"],
        "cas_numbers": ["111-30-8"],
        "chemical_names": [],
    }
    return AnnexEntry(**{**base, **overrides})  # type: ignore[arg-type]


PAGES = ["표지 머리말", "글루타랄(펜탄-\n1,5-디알) 0.1% 111-30-8", "다른 원료 50-00-0"]


def test_columns_are_exactly_the_requested_ones() -> None:
    assert COLUMNS == (
        "항목 id", "별표", "분류", "PDF 쪽수", "원문 이름", "파싱된 이름", "한도", "비고",
        "CAS", "화학물질명", "판정(O/X)", "오류 유형", "메모",
    )  # fmt: skip


def test_page_found_even_when_pdf_text_breaks_lines() -> None:
    assert find_pdf_pages(entry(), PAGES) == "2"


def test_multiple_name_hits_are_narrowed_by_cas_else_listed_as_candidates() -> None:
    pages = ["글루타랄(펜탄-1,5-디알) 설명", "글루타랄(펜탄-1,5-디알) 111-30-8"]

    assert find_pdf_pages(entry(), pages) == "2"
    assert find_pdf_pages(entry(cas_numbers=[], cas_raw=[]), pages) == "1/2 (후보)"


def test_page_found_by_cas_when_name_differs_and_not_found_message() -> None:
    assert find_pdf_pages(entry(name="전혀 다른 표기의 이름"), PAGES) == "2 (CAS로 찾음)"
    assert find_pdf_pages(entry(name="없는이름", cas_numbers=["1-1-1"]), PAGES) == "찾지 못함"


def test_row_shows_cas_raw_and_tags_for_footnote_and_new() -> None:
    e = entry(
        name_lines=["가", "나"],
        footnote_marks=["1"],
        is_new=True,
        cas_raw=["65-49-6", "133-15-63"],
        cas_numbers=["65-49-6"],
        chemical_names=["x", "y"],
    )

    row = build_sheet_rows([e], {2: PAGES})[0]

    assert row["CAS"] == "65-49-6 ; 133-15-63"  # 원문 오기도 보이게
    assert row["파싱된 이름"] == "가 | 나 [각주 1)] [신설]"
    assert row["화학물질명"] == "x ; y"
    assert row["판정(O/X)"] == row["오류 유형"] == row["메모"] == ""
    assert row["분류"] == "보존제"


def test_annex1_row_has_placeholder_category() -> None:
    e = entry(annex=1, category=None, limit_raw=None, note_raw=None)

    row = build_sheet_rows([e], {1: PAGES})[0]

    assert row["분류"] == "(없음)"
    assert row["한도"] == row["비고"] == ""


def test_sheet_is_utf8_with_bom_and_reads_back(tmp_path: Path) -> None:
    path = tmp_path / "s.csv"
    write_sheet(build_sheet_rows([entry()], {2: PAGES}), path)

    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # 엑셀이 한글을 깨뜨리지 않도록 BOM
    assert b"\r\n" not in raw
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert list(rows[0]) == list(COLUMNS)
    assert rows[0]["원문 이름"] == "글루타랄(펜탄-1,5-디알)"
