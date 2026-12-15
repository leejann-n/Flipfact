"""근거 이미지 위치 찾기 테스트 (표 행 구조만 다루고 PDF는 열지 않는다)."""

from pathlib import Path

import pytest

from flipfact.eval.regulation_evidence import (
    RowSpan,
    extract_cas,
    locate_entry,
    render_entry_image,
    spill_onto_next_page,
    tail_of_first_part,
)

HEADER = ["원료명", "CAS No.", "화학물질명"]
ROWS = [
    HEADER,
    ["가나다라마", "11-11-1", "가"],
    ["나다라마바", "22-22-2", "나"],
    [None, "33-33-3", "나2"],
    ["가나다라마", "44-44-4", "다"],  # 같은 이름의 다른 항목
]


def test_extract_cas_finds_values_in_loose_text() -> None:
    assert extract_cas("301-04-2/ ; 15347-57-6") == ["301-04-2", "15347-57-6"]
    assert extract_cas("-") == []


def test_entry_spans_until_next_row_with_a_name() -> None:
    assert locate_entry(ROWS, "나다라마바", ["22-22-2"], continuation=False) == RowSpan(2, 3)


def test_same_name_is_disambiguated_by_cas() -> None:
    assert locate_entry(ROWS, "가나다라마", ["44-44-4"], continuation=False) == RowSpan(4, 4)


def test_ambiguous_or_missing_entry_returns_none() -> None:
    assert locate_entry(ROWS, "가나다라마", [], continuation=False) is None  # CAS 없이는 모호
    assert locate_entry(ROWS, "없는이름", ["11-11-1"], continuation=False) is None


def test_continuation_starts_right_after_the_header() -> None:
    rows = [HEADER, ["산염", "", "페네톨"], ["다음항목", "55-55-5", "x"]]

    assert locate_entry(rows, "무관", [], continuation=True) == RowSpan(1, 1)


def test_first_part_of_split_entry_runs_to_the_end_of_the_table() -> None:
    assert tail_of_first_part(ROWS, "나다라마바", ["22-22-2"]) == RowSpan(2, 4)


def test_spill_follows_blank_name_rows_only() -> None:
    nxt = [HEADER, [None, "7-7-7", "x"], ["", "8-8-8", "y"], ["새항목", "9-9-9", "z"]]

    assert spill_onto_next_page(nxt) == RowSpan(1, 2)
    assert spill_onto_next_page([HEADER, ["새항목", "9-9-9", "z"]]) is None


def test_spill_treats_name_only_first_row_as_a_fragment() -> None:
    assert spill_onto_next_page([HEADER, ["산염", "", ""], ["새", "1-1-1", "z"]]) == RowSpan(1, 1)


REAL = Path("data/raw/regulation/20261215")


@pytest.mark.skipif(not REAL.exists(), reason="원본 PDF가 없다")
def test_real_pdf_renders_an_image_for_a_known_entry(tmp_path: Path) -> None:
    pdf = next(REAL.glob("[[]별표 1]*.pdf"))
    out = tmp_path / "e.png"

    problems = render_entry_image(pdf, [27], "4-아미노벤조익애씨드", ["150-13-0"], out)

    assert problems == []
    assert out.stat().st_size > 1000
