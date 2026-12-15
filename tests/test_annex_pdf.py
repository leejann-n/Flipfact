"""PDF 추출기 테스트. 실제 PDF에서 관찰한 행 모양을 합성 표 데이터로 재현한다."""

import ast
from pathlib import Path

import pytest

from flipfact.ingest.annex_pdf import PdfTable, build_pdf_entries, extract_annex_entries

H1 = ["원료명", "CAS No.", "화학물질명"]
H2 = ["원 료 명", "사 용 한 도", "비 고", "CAS No.", "화학물질명"]


def table(page: int, rows: list[list[str | None]], *, cont: bool = False) -> PdfTable:
    return PdfTable(page=page, continues_previous=cont, rows=rows)


# ---- 기본 묶기 -----------------------------------------------------------------------------


def test_simple_entries_annex1() -> None:
    entries = build_pdf_entries(
        [table(1, [H1, ["갈란타민", "357-70-0", ""], ["갈라민", "65-29-2", ""]])], 1
    )

    assert [e.name for e in entries] == ["갈란타민", "갈라민"]
    assert entries[0].cas == ["357-70-0"]
    assert entries[0].chem == []
    assert entries[1].seq == 2
    assert entries[0].page == 1


def test_merged_name_cell_none_rows_join_the_previous_entry() -> None:
    entries = build_pdf_entries(
        [
            table(
                1,
                [
                    H1,
                    ["납 및 그 화합물", "7439-92-1", "납"],
                    [None, "301-04-2/\n15347-57-6", "아세트산납"],
                    ["다음 항목", "50-00-0", ""],
                ],
            )
        ],
        1,
    )

    assert len(entries) == 2
    assert entries[0].cas == ["7439-92-1", "301-04-2/\n15347-57-6"]
    assert entries[0].chem == ["납", "아세트산납"]


def test_annex2_columns() -> None:
    entries = build_pdf_entries(
        [
            table(
                1,
                [
                    H2,
                    ["글루타랄", "0.1%", "에어로졸 사용금지", "111-30-8", ""],
                    ["데하이드로", "0.6%", "", "16807-48-0 /\n520-45-6", "데하이드로"],
                    [None, None, None, "4418-26-2", "소듐"],
                ],
            )
        ],
        2,
    )

    assert entries[0].limit == "0.1%"
    assert entries[0].note == "에어로졸 사용금지"
    assert entries[1].cas == ["16807-48-0 /\n520-45-6", "4418-26-2"]
    assert entries[1].chem == ["데하이드로", "소듐"]


# ---- 쪽 경계 -------------------------------------------------------------------------------


def test_page_top_row_with_cas_continues_the_previous_entry() -> None:
    """실제 모양: 쪽 2 첫 행이 ['', CAS, 화학물질명] (별표 1)."""
    entries = build_pdf_entries(
        [
            table(1, [H1, ["네오디뮴 및 그 염류", "7440-00-8", "네오디뮴"]]),
            table(
                2,
                [H1, ["", "13709-42-7", "네오디뮴\n플루오라이드"], ["니켈", "7440-02-0", ""]],
                cont=True,
            ),
        ],
        1,
    )

    assert [e.name for e in entries] == ["네오디뮴 및 그 염류", "니켈"]
    assert entries[0].cas == ["7440-00-8", "13709-42-7"]


def test_page_top_name_fragment_is_appended_to_previous_name() -> None:
    """실제 모양: 쪽 1 끝 `3, 4-디클로로벤질` + 쪽 2 첫 행 `알코올`만 있는 행."""
    entries = build_pdf_entries(
        [
            table(1, [H2, ["3, 4-디클로로벤질", "0.15%", "", "1805-32-9", ""]]),
            table(
                2, [H2, ["알코올", "", "", "", ""], ["다음", "1%", "", "50-00-0", ""]], cont=True
            ),
        ],
        2,
    )

    assert [e.name for e in entries] == ["3, 4-디클로로벤질알코올", "다음"]
    assert entries[0].cas == ["1805-32-9"]


def test_page_top_chem_fragment_is_appended_to_last_chem_item() -> None:
    entries = build_pdf_entries(
        [
            table(1, [H2, ["프로피오네이트류", "1%", "", "137-40-6", "소듐프로\n피오네이"]]),
            table(
                2, [H2, ["", "", "", "", "트"], [None, None, None, "327-62-8", "포타슘"]], cont=True
            ),
        ],
        2,
    )

    assert entries[0].chem == ["소듐프로\n피오네이트", "포타슘"]
    assert entries[0].cas == ["137-40-6", "327-62-8"]


def test_new_table_after_heading_does_not_attach_to_previous_page() -> None:
    entries = build_pdf_entries(
        [
            table(1, [H2, ["보존제 항목", "1%", "", "50-00-0", ""]]),
            table(2, [H2, ["알코올 같은 이름", "", "", "", ""]], cont=False),
        ],
        2,
    )

    assert [e.name for e in entries] == ["보존제 항목", "알코올 같은 이름"]


def test_continuation_row_with_no_entry_before_it_is_an_error() -> None:
    with pytest.raises(ValueError, match="첫 항목"):
        build_pdf_entries([table(1, [H1, [None, "50-00-0", ""]])], 1)


def test_row_without_cas_in_the_middle_is_kept_and_flagged() -> None:
    entries = build_pdf_entries(
        [table(1, [H1, ["가", "50-00-0", ""], [None, "", "이름만 있는 행"]])], 1
    )

    assert entries[0].chem == ["이름만 있는 행"]
    assert "CAS 없는" in entries[0].anomalies[0]


def test_entry_starting_at_page_top_is_marked() -> None:
    """쪽 맨 위 첫 행에서 시작한 항목은 표시한다. (잘린 항목의 나머지일 수 있다)"""
    entries = build_pdf_entries(
        [
            table(1, [H1, ["앞 항목", "50-00-0", ""], ["중간 항목", "64-17-5", ""]]),
            table(2, [H1, ["쪽 위 항목", "67-56-1", ""], ["그 다음", "67-63-0", ""]], cont=True),
            table(3, [H1, ["새 표 첫 항목", "75-09-2", ""]], cont=False),
        ],
        1,
    )

    assert {e.name: e.starts_at_page_top for e in entries} == {
        "앞 항목": False,
        "중간 항목": False,
        "쪽 위 항목": True,
        "그 다음": False,
        "새 표 첫 항목": False,  # 소제목 아래 새 표는 쪽 맨 위라도 이어짐이 아니다
    }


# ---- 검증 ----------------------------------------------------------------------------------


def test_missing_header_row_is_an_error() -> None:
    with pytest.raises(ValueError, match="머리글"):
        build_pdf_entries([table(1, [["갈란타민", "357-70-0", ""]])], 1)


def test_unsupported_column_count_is_an_error() -> None:
    with pytest.raises(ValueError, match="열 개수"):
        build_pdf_entries([table(1, [["원료명", "CAS"]])], 1)


def test_extractor_does_not_import_the_hwpx_parser() -> None:
    """독립성: PDF 추출기는 HWPX 파서와 그쪽 정제 함수를 import하지 않는다."""
    path = Path(__file__).parents[1] / "src/flipfact/ingest/annex_pdf.py"
    imported: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)

    assert not {m for m in imported if m.startswith("flipfact.ingest")}


# ---- 실제 파일 (있을 때만) -------------------------------------------------------------------

REAL = Path(__file__).parents[1] / "data" / "raw" / "regulation" / "20261215"


@pytest.mark.skipif(not REAL.exists(), reason="원본 PDF가 없다 (gitignore 대상)")
@pytest.mark.parametrize("annex", [1, 2])
def test_real_pdf_extraction_runs_and_every_entry_has_a_name(annex: int) -> None:
    entries = extract_annex_entries(next(REAL.glob(f"[[]별표 {annex}]*.pdf")), annex)

    assert len(entries) > 200
    assert all(e.name.strip() for e in entries)
    assert [e.seq for e in entries] == list(range(1, len(entries) + 1))
