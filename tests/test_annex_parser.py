"""별표 파서 테스트. 실제 HWPX와 같은 XML 구조의 합성 파일로 검증한다.

원본 HWPX는 gitignore 대상이라 CI에는 없다. 실제 파일이 있을 때만 도는 테스트는 맨 아래에 있다.
"""

from datetime import date
from pathlib import Path

import pytest

from flipfact.ingest.annex_parser import AnnexSource, AnnexTable, parse_annex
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

SOURCE = AnnexSource(
    law_name="화장품 안전기준 등에 관한 규정",
    notice_no="식약처고시 제2026-19호",
    effective_date=date(2026, 3, 18),
)


def parse1(tmp_path: Path, *rows: str, notes: list[str] | None = None) -> AnnexTable:
    body = [para("[별표 1]"), para_with_table(table(ANNEX1_HEADER, *rows))]
    body += [para(n) for n in notes or []]
    tables = parse_annex(write_hwpx(tmp_path / "a1.hwpx", *body), 1, SOURCE)
    assert len(tables) == 1
    return tables[0]


# ---- 항목 묶기 -----------------------------------------------------------------------------


def test_simple_entries(tmp_path: Path) -> None:
    t = parse1(
        tmp_path,
        row(cell(0, 1, "갈란타민"), cell(1, 1, "357-70-0"), cell(2, 1, "")),
        row(cell(0, 2, "갈라민"), cell(1, 2, "-"), cell(2, 2, "")),
    )

    assert [e.name for e in t.entries] == ["갈란타민", "갈라민"]
    assert t.entries[0].cas_numbers == ["357-70-0"]
    assert t.entries[1].cas_numbers == []
    assert t.entries[1].flags == []  # "-"는 CAS 없음이라는 뜻이지 오류가 아니다
    assert t.entries[0].seq == 1
    assert t.entries[1].source_id == "식약처고시 제2026-19호 별표 1 #2"


def test_rows_without_name_cell_belong_to_previous_entry(tmp_path: Path) -> None:
    """원료명 셀이 세로로 병합된 경우: 다음 행에는 CAS 셀만 있다."""
    t = parse1(
        tmp_path,
        row(cell(0, 1, "감광소", row_span=2), cell(1, 1, "3571-88-8"), cell(2, 1, "플라토닌")),
        row(cell(1, 2, "15763-48-1"), cell(2, 2, "쿼터늄-73")),
        row(cell(0, 3, "다음 항목"), cell(1, 3, "50-00-0"), cell(2, 3, "")),
    )

    assert len(t.entries) == 2
    assert t.entries[0].cas_numbers == ["3571-88-8", "15763-48-1"]
    assert t.entries[0].chemical_names == ["플라토닌", "쿼터늄-73"]
    assert t.entries[0].flags == []
    assert t.entries[1].name == "다음 항목"


def test_span_mismatch_is_flagged(tmp_path: Path) -> None:
    t = parse1(tmp_path, row(cell(0, 1, "가", row_span=3), cell(1, 1, "50-00-0"), cell(2, 1, "")))

    assert "span_mismatch" in t.entries[0].flags


def test_name_split_across_runs_is_concatenated(tmp_path: Path) -> None:
    run_split = (
        "<hp:tc><hp:subList><hp:p><hp:run><hp:t>데하이드로아세틱애씨드(3-아세틸</hp:t></hp:run>"
        "<hp:run><hp:t>-6-메칠피란-2,4(3H)-디온) 및 그 염류</hp:t></hp:run></hp:p></hp:subList>"
        '<hp:cellAddr colAddr="0" rowAddr="1"/><hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>'
    )
    t = parse1(tmp_path, row(run_split, cell(1, 1, "520-45-6"), cell(2, 1, "")))

    assert (
        t.entries[0].name == "데하이드로아세틱애씨드(3-아세틸-6-메칠피란-2,4(3H)-디온) 및 그 염류"
    )


# ---- 한글 수식(<hp:equation>) ------------------------------------------------------------


def equation_cell(col: int, row: int, before: str, script: str, after: str) -> str:
    """원문 모양: 글자(t) - 수식(equation/script) - 글자(t)가 각각 run에 들어 있다."""
    return (
        f"<hp:tc><hp:subList><hp:p><hp:run><hp:t>{before}</hp:t></hp:run>"
        f'<hp:run><hp:equation version="Equation Version 60"><hp:script>{script}</hp:script>'
        f"</hp:equation></hp:run><hp:run><hp:t>{after}</hp:t></hp:run></hp:p></hp:subList>"
        f'<hp:cellAddr colAddr="{col}" rowAddr="{row}"/>'
        '<hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>'
    )


def test_equation_script_is_read_in_document_order(tmp_path: Path) -> None:
    """수식 안의 글자가 사라지면 `벤잘코늄클로라이드 ()`처럼 괄호만 남는다. (실제 오류 사례)"""
    t = parse1(
        tmp_path,
        row(
            cell(0, 1, "벤잘코늄클로라이드"),
            cell(1, 1, "63449-41-2"),
            equation_cell(2, 1, "벤잘코늄클로라이드 (", "C _{10}", ")"),
        ),
    )

    assert t.entries[0].chemical_names == ["벤잘코늄클로라이드 (C10)"]
    assert "equation_text" in t.entries[0].flags


def test_equation_with_empty_group_prefix_is_flattened(tmp_path: Path) -> None:
    t = parse1(
        tmp_path,
        row(
            cell(0, 1, "가"),
            cell(1, 1, "50-00-0"),
            equation_cell(2, 1, "베헨트라이모늄클로라이드 (", "{}_{C _{22}}", ")"),
        ),
    )

    assert t.entries[0].chemical_names == ["베헨트라이모늄클로라이드 (C22)"]


def test_entry_without_equation_has_no_equation_flag(tmp_path: Path) -> None:
    t = parse1(tmp_path, row(cell(0, 1, "가"), cell(1, 1, "50-00-0"), cell(2, 1, "")))

    assert "equation_text" not in t.entries[0].flags


# ---- 셀 안의 여러 문단 ---------------------------------------------------------------------


def test_cas_numbers_in_separate_paragraphs_do_not_merge(tmp_path: Path) -> None:
    """문단을 구분자 없이 이으면 `133-53-9`와 `30581-95-4`가 붙어서 둘 다 사라진다."""
    t = parse1(
        tmp_path,
        row(cell(0, 1, "가"), cell(1, 1, ["133-53-9", "30581-95-4"]), cell(2, 1, "")),
    )

    assert t.entries[0].cas_numbers == ["133-53-9", "30581-95-4"]
    assert t.entries[0].cas_raw == ["133-53-9", "30581-95-4"]


def test_multiline_name_keeps_every_line(tmp_path: Path) -> None:
    t = parse1(
        tmp_path,
        row(
            cell(0, 1, ["과황산나트륨", "과황산암모늄", "과황산칼륨"]),
            cell(1, 1, ["7775-27-1", "7727-54-0", "7727-21-1"]),
            cell(2, 1, ""),
        ),
    )

    entry = t.entries[0]
    assert entry.name == "과황산나트륨"
    assert entry.name_lines == ["과황산나트륨", "과황산암모늄", "과황산칼륨"]
    assert entry.name_raw == "과황산나트륨\n과황산암모늄\n과황산칼륨"
    assert "name_multiline" in entry.flags
    assert len(entry.cas_numbers) == 3


# ---- 각주·신설 -----------------------------------------------------------------------------

FOOTNOTE = "2. 1)표시는 [별표 2] 염모제 성분에서 정한 기준에 적합한 경우는 제외한다."


def test_footnote_mark_is_split_and_linked_to_its_text(tmp_path: Path) -> None:
    t = parse1(
        tmp_path,
        row(cell(0, 1, "아닐린1)"), cell(1, 1, "62-53-3"), cell(2, 1, "")),
        row(cell(0, 2, "페놀"), cell(1, 2, "108-95-2"), cell(2, 2, "")),
        notes=["※ 유의사항", FOOTNOTE],
    )

    assert t.entries[0].name == "아닐린"
    assert t.entries[0].footnote_marks == ["1"]
    assert t.entries[1].footnote_marks == []
    assert t.footnotes == {"1": "[별표 2] 염모제 성분에서 정한 기준에 적합한 경우는 제외한다."}


def test_footnote_mark_after_unbalanced_parenthesis_name(tmp_path: Path) -> None:
    """원문에 괄호 짝이 안 맞는 이름이 있다. 이름 끝의 `No. 2)`를 각주로 오해하면 안 된다."""
    t = parse1(
        tmp_path,
        row(cell(0, 1, "가)나(예 : 자색 No. 2)1)"), cell(1, 1, "50-00-0"), cell(2, 1, "")),
        notes=[FOOTNOTE],
    )

    assert t.entries[0].footnote_marks == ["1"]
    assert t.entries[0].name == "가)나(예 : 자색 No. 2)"


def test_parentheses_that_look_like_footnotes_are_kept(tmp_path: Path) -> None:
    t = parse1(
        tmp_path,
        row(cell(0, 1, "솔벤트레드(No. 1)"), cell(1, 1, "50-00-0"), cell(2, 1, "")),
        row(cell(0, 2, "비타민 K1)"), cell(1, 2, "50-00-0"), cell(2, 2, "")),
        notes=[FOOTNOTE],
    )

    assert t.entries[0].name == "솔벤트레드(No. 1)"
    assert t.entries[0].footnote_marks == []


def test_marks_without_defined_footnote_are_not_stripped(tmp_path: Path) -> None:
    t = parse1(tmp_path, row(cell(0, 1, "가나다1)"), cell(1, 1, "50-00-0"), cell(2, 1, "")))

    assert t.entries[0].name == "가나다1)"


def test_new_marker_is_split_and_flagged(tmp_path: Path) -> None:
    t = parse1(tmp_path, row(cell(0, 1, "새원료(신설)"), cell(1, 1, "50-00-0"), cell(2, 1, "")))

    assert t.entries[0].name == "새원료"
    assert t.entries[0].is_new is True
    assert t.entries[0].name_raw == "새원료(신설)"


# ---- CAS 원문 오기 -------------------------------------------------------------------------


def test_ec_number_in_cas_column_is_flagged_not_fixed(tmp_path: Path) -> None:
    t = parse1(
        tmp_path,
        row(cell(0, 1, "부토피프린"), cell(1, 1, ["55837-15-5", "280-855-6"]), cell(2, 1, "")),
    )

    assert t.entries[0].cas_numbers == ["55837-15-5"]
    assert t.entries[0].cas_raw == ["55837-15-5", "280-855-6"]
    assert "cas_looks_like_ec" in t.entries[0].flags


def test_malformed_cas_is_flagged_even_with_a_valid_one(tmp_path: Path) -> None:
    t = parse1(
        tmp_path,
        row(cell(0, 1, "가"), cell(1, 1, ["65-49-6", "133-15-63"]), cell(2, 1, "")),
    )

    assert t.entries[0].cas_numbers == ["65-49-6"]
    assert "cas_malformed" in t.entries[0].flags


def test_cas_with_only_unparseable_value_is_flagged(tmp_path: Path) -> None:
    t = parse1(tmp_path, row(cell(0, 1, "가"), cell(1, 1, "ABC"), cell(2, 1, "")))

    assert "cas_unparsed" in t.entries[0].flags


def test_cas_checksum_mismatch_is_flagged(tmp_path: Path) -> None:
    t = parse1(tmp_path, row(cell(0, 1, "가"), cell(1, 1, "7732-18-6"), cell(2, 1, "")))

    assert t.entries[0].cas_numbers == ["7732-18-6"]
    assert "cas_checksum_mismatch" in t.entries[0].flags


# ---- 별표 2: 한도·구분·유의사항 --------------------------------------------------------------


def parse2(tmp_path: Path) -> list[AnnexTable]:
    preservatives = table(
        ANNEX2_HEADER,
        row(
            cell(0, 1, "글루타랄"),
            cell(1, 1, "0.1%"),
            cell(2, 1, "에어로졸에는 사용금지"),
            cell(3, 1, "111-30-8"),
            cell(4, 1, ""),
        ),
        row(
            cell(0, 2, "데하이드로아세틱애씨드", row_span=2),
            cell(1, 2, "데하이드로아세틱애씨드로서 0.6%", row_span=2),
            cell(2, 2, "", row_span=2),
            cell(3, 2, "16807-48-0 / 520-45-6"),
            cell(4, 2, "데하이드로아세틱애씨드"),
        ),
        row(cell(3, 3, "520-45-6"), cell(4, 3, "")),
    )
    uv = table(
        ANNEX2_HEADER,
        row(
            cell(0, 1, "드로메트리졸"),
            cell(1, 1, "1.0 %"),
            cell(2, 1, ""),
            cell(3, 1, "2440-22-4"),
            cell(4, 1, ""),
        ),
    )
    body = [
        para("[별표 2]"),
        para("* 보존제 성분"),
        para_with_table(preservatives),
        para("※ 유의사항"),
        para("1. 이 표에 지정된 원료를 알기 쉽게 ..."),
        para("2. 염류의 예 : 소듐, 포타슘, 칼슘"),
        para("3. 에스텔류 : 메칠, 에칠, 프로필"),
        para_with_table(uv, "* 자외선 차단성분"),  # 소제목이 표와 같은 문단 안에 있다
        para("3. 염류 : 양이온염으로 소듐, 포타슘"),
    ]
    return parse_annex(write_hwpx(tmp_path / "a2.hwpx", *body), 2, SOURCE)


def test_annex2_categories_from_both_heading_styles(tmp_path: Path) -> None:
    tables = parse2(tmp_path)

    assert [t.category for t in tables] == ["보존제", "자외선 차단"]
    assert tables[0].entries[0].id == "a2-보존제-0001"
    assert tables[1].entries[0].source_id == "식약처고시 제2026-19호 별표 2 자외선 차단 #1"


def test_limit_raw_is_kept_and_only_simple_percent_is_numeric(tmp_path: Path) -> None:
    tables = parse2(tmp_path)
    glutaral, dehydro = tables[0].entries
    (uv,) = tables[1].entries

    assert glutaral.limit_raw == "0.1%"
    assert glutaral.limit_percent == 0.1
    assert glutaral.note_raw == "에어로졸에는 사용금지"
    assert dehydro.limit_raw == "데하이드로아세틱애씨드로서 0.6%"
    assert dehydro.limit_percent is None  # 조건이 붙은 한도는 해석하지 않는다
    assert uv.limit_percent == 1.0  # "1.0 %"처럼 공백이 있어도 단순 형태


def test_slash_separated_cas_in_one_cell_and_extra_row(tmp_path: Path) -> None:
    dehydro = parse2(tmp_path)[0].entries[1]

    assert dehydro.cas_numbers == ["16807-48-0", "520-45-6"]
    assert dehydro.flags == []


def test_definitions_are_stored_per_table(tmp_path: Path) -> None:
    tables = parse2(tmp_path)

    assert set(tables[0].definitions) == {"염류", "에스텔류"}
    assert tables[0].definitions["에스텔류"].endswith("메칠, 에칠, 프로필")
    assert set(tables[1].definitions) == {"염류"}
    assert len(tables[0].notes) == 4


def test_unknown_annex2_heading_is_an_error(tmp_path: Path) -> None:
    body = [para("* 처음 보는 성분"), para_with_table(table(ANNEX2_HEADER))]

    with pytest.raises(ValueError, match="구분"):
        parse_annex(write_hwpx(tmp_path / "bad.hwpx", *body), 2, SOURCE)


def test_missing_name_column_is_an_error(tmp_path: Path) -> None:
    bad_header = row(cell(0, 0, "이름"), cell(1, 0, "CAS No."))

    with pytest.raises(ValueError, match="원료명"):
        parse_annex(
            write_hwpx(tmp_path / "bad.hwpx", para_with_table(table(bad_header))), 1, SOURCE
        )


# ---- 실제 파일 (있을 때만) -------------------------------------------------------------------

REAL_DIR = Path(__file__).parents[1] / "data" / "raw" / "regulation" / "20261215"


@pytest.mark.skipif(not REAL_DIR.exists(), reason="원본 HWPX가 없다 (gitignore 대상)")
def test_real_files_entry_counts() -> None:
    annex1 = next(REAL_DIR.glob("[[]별표 1]*.hwpx"))
    annex2 = next(REAL_DIR.glob("[[]별표 2]*.hwpx"))

    t1 = parse_annex(annex1, 1, SOURCE)
    t2 = parse_annex(annex2, 2, SOURCE)

    assert [len(t.entries) for t in t1] == [1077]
    assert {t.category: len(t.entries) for t in t2} == {
        "보존제": 59,
        "자외선 차단": 32,
        "염모제": 75,
        "기타": 82,
    }
    entries = [e for t in (*t1, *t2) for e in t.entries]
    assert len({e.id for e in entries}) == len(entries) == 1325
    assert not any("span_mismatch" in e.flags or "name_empty" in e.flags for e in entries)
    assert sum(e.limit_percent is not None for t in t2 for e in t.entries) == 104
    assert sum(bool(e.footnote_marks) for e in t1[0].entries) == 62
    equation_entries = [e for t in t2 for e in t.entries if "equation_text" in e.flags]
    assert [e.id for e in equation_entries] == ["a2-보존제-0013", "a2-보존제-0031"]
    assert "벤잘코늄클로라이드 (C10)" in equation_entries[0].chemical_names
