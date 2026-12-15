"""원료성분정보 정제 테스트. fixture는 실제 API 응답에서 뽑은 16행이다."""

import json
from pathlib import Path
from typing import Any

import pytest

from flipfact.ingest.ingredients import (
    Ingredient,
    build_ingredients,
    cas_checksum_valid,
    clean_ingredient,
    clean_text,
    make_ingredient_id,
    parse_cas_numbers,
    split_synonyms,
)

FIXTURE = Path(__file__).parent / "fixtures" / "data_go_kr" / "ingredients_sample.json"
RAW: list[dict[str, Any]] = json.loads(FIXTURE.read_text(encoding="utf-8"))


def clean(index: int) -> Ingredient:
    return clean_ingredient(RAW[index])


# ---- 텍스트 정리 ---------------------------------------------------------------------------


def test_clean_text_collapses_whitespace_and_html_breaks() -> None:
    assert clean_text("  a \t\n b\r<BR/>c  ") == "a b c"
    assert clean_text("x<br>y") == "x y"


def test_clean_text_applies_nfkc() -> None:
    assert clean_text("H₂O") == "H2O"
    assert clean_text("ＡＢＣ") == "ABC"


@pytest.mark.parametrize("value", [None, "", "   ", "\t\n"])
def test_clean_text_returns_none_for_blank(value: str | None) -> None:
    assert clean_text(value) is None


# ---- CAS -----------------------------------------------------------------------------------


def test_cas_checksum() -> None:
    assert cas_checksum_valid("7732-18-5")  # 물
    assert cas_checksum_valid("50-00-0")  # 폼알데하이드
    assert not cas_checksum_valid("7732-18-6")


def test_parse_cas_numbers_handles_separators_notes_and_duplicates() -> None:
    assert parse_cas_numbers("328-39-2(DL-)\r,61-90-5(L-)") == ["328-39-2", "61-90-5"]
    assert parse_cas_numbers("342889-37-6 \t\r,60-33-3") == ["342889-37-6", "60-33-3"]
    assert parse_cas_numbers("62755-21-9(generic)\r,62755-21-9") == ["62755-21-9"]
    assert parse_cas_numbers("12/5/85") == []
    assert parse_cas_numbers(None) == []


def test_parse_cas_numbers_accepts_unicode_hyphens() -> None:
    """실제 데이터에 있던 비분리 하이픈(U+2011) 표기 (6614‑96‑6)."""
    assert parse_cas_numbers("6614‑96‑6") == ["6614-96-6"]
    assert parse_cas_numbers("50–00−0") == ["50-00-0"]


def test_parse_cas_numbers_does_not_match_inside_longer_digit_runs() -> None:
    assert parse_cas_numbers("133-53-930581-95-4") == []


# ---- 이명 분리 -----------------------------------------------------------------------------


def test_split_synonyms_on_comma_and_newline() -> None:
    assert split_synonyms("리치열매추출물,여지열매추출물") == ["리치열매추출물", "여지열매추출물"]
    assert split_synonyms("콜로이달백금\r\n백금클로이드") == ["콜로이달백금", "백금클로이드"]


def test_split_synonyms_keeps_slash_and_digit_commas() -> None:
    assert split_synonyms("말로우꽃/잎/줄기추출물") == ["말로우꽃/잎/줄기추출물"]
    assert split_synonyms("에칠2,2-디메칠하이드로신남알") == ["에칠2,2-디메칠하이드로신남알"]


def test_split_synonyms_dedupes_and_drops_the_standard_name() -> None:
    assert split_synonyms("가지추출물, 가지추출물,가지열매추출물", exclude="가지열매추출물") == [
        "가지추출물"
    ]
    assert split_synonyms(None) == []


# ---- 성분 한 건 정제 (fixture) --------------------------------------------------------------


def test_normal_row() -> None:
    item = clean(0)

    assert item.name_ko == "가지열매추출물"
    assert item.name_inci == "Solanum Melongena (Eggplant) Fruit Extract"
    assert item.cas_numbers == ["84012-19-1"]
    assert item.aliases == ["가지추출물"]
    assert item.flags == []
    assert item.has_composite_notation is False
    assert item.id == make_ingredient_id("가지열매추출물")


def test_null_fields_become_empty_values() -> None:
    item = clean(1)

    assert item.name_ko == "가공소금"
    assert item.name_inci is None
    assert item.cas_numbers == []
    assert item.cas_raw is None
    assert item.origin_definition is None
    assert item.aliases == []


def test_name_with_surrounding_whitespace_is_cleaned_and_flagged() -> None:
    assert clean(2).name_ko == "아세틸트라이펩타이드-146"
    assert "name_ko_cleaned" in clean(2).flags
    assert clean(3).name_ko == "커피콩수"
    assert "name_ko_cleaned" in clean(3).flags


def test_multiple_cas_and_raw_is_preserved() -> None:
    assert clean(4).cas_numbers == ["10015-67-5", "68171-52-8"]
    assert clean(5).cas_numbers == ["328-39-2", "61-90-5"]
    assert clean(5).cas_raw == "328-39-2(DL-)\r,61-90-5(L-)"


def test_date_corrupted_cas_is_flagged_not_kept() -> None:
    item = clean(6)

    assert item.cas_numbers == []
    assert item.cas_raw == "12/5/85"
    assert "cas_unparsed" in item.flags


def test_cas_checksum_mismatch_is_kept_but_flagged() -> None:
    item = clean(7)

    assert item.cas_numbers == ["94226-48-5"]
    assert "cas_checksum_mismatch" in item.flags


def test_aliases_from_fixture_rows() -> None:
    assert clean(8).aliases == ["리치열매추출물", "여지열매추출물"]
    assert clean(9).aliases == ["말로우꽃/잎/줄기추출물"]
    assert clean(10).aliases == ["콜로이달백금", "백금클로이드"]
    assert clean(11).aliases == ["에칠2,2-디메칠하이드로신남알"]


def test_english_name_with_newline_is_cleaned_and_flagged() -> None:
    item = clean(12)

    assert item.name_inci == ("Helianthus Annuus (Sunflower) Seed Wax Helianthus Annuus Seed Cera")
    assert "name_inci_cleaned" in item.flags


def test_composite_notation_flag() -> None:
    assert clean(9).has_composite_notation is True  # 슬래시
    assert clean(13).has_composite_notation is True
    assert clean(14).has_composite_notation is True  # 대괄호
    assert clean(0).has_composite_notation is False


def test_origin_html_break_is_removed() -> None:
    origin = clean(15).origin_definition

    assert origin is not None
    assert "<BR" not in origin.upper()
    assert origin.endswith("* Cannabis sativa의 성숙한 줄기만 사용 가능")


def test_blank_name_is_rejected() -> None:
    with pytest.raises(ValueError):
        clean_ingredient({"INGR_KOR_NAME": " \t ", "INGR_ENG_NAME": None})


# ---- ID와 전체 구성 -------------------------------------------------------------------------


def test_ingredient_id_is_stable_and_whitespace_insensitive() -> None:
    assert make_ingredient_id("글리세린") == make_ingredient_id("글리세린")
    assert make_ingredient_id("글리세린").startswith("ing_")
    assert len(make_ingredient_id("글리세린")) == len("ing_") + 12
    assert make_ingredient_id("글리세린") != make_ingredient_id("정제수")
    assert clean_ingredient({"INGR_KOR_NAME": " 글리세린\n"}).id == make_ingredient_id("글리세린")


def test_build_ingredients_from_fixture_has_unique_ids() -> None:
    items = build_ingredients(RAW)

    assert len(items) == len(RAW)
    assert len({i.id for i in items}) == len(items)


def test_build_ingredients_rejects_duplicate_names_after_cleaning() -> None:
    rows = [{"INGR_KOR_NAME": "글리세린"}, {"INGR_KOR_NAME": " 글리세린\n"}]

    with pytest.raises(ValueError, match="글리세린"):
        build_ingredients(rows)
