"""규제정보 API 정제 테스트. 행 형태는 실제 응답(2026-12-15 수집)에서 가져왔다."""

from typing import Any

from flipfact.ingest.regulation_api import (
    RegulationEntry,
    build_regulation_entries,
    parse_countries,
)


def row(name: str, eng: str | None = None, proh: str | None = None, limit: str | None = None):
    return {
        "INGR_STD_NAME": name,
        "INGR_ENG_NAME": eng,
        "PROH_NATIONAL": proh,
        "LIMIT_NATIONAL": limit,
    }


def one(rows: list[dict[str, Any]]) -> RegulationEntry:
    entries = build_regulation_entries(rows)
    assert len(entries) == 1
    return entries[0]


# ---- 나라 목록 -----------------------------------------------------------------------------


def test_parse_countries_splits_on_comma_and_sorts() -> None:
    assert parse_countries("EU,브라질,한국") == ["EU", "브라질", "한국"]
    assert parse_countries("한국,EU") == ["EU", "한국"]


def test_parse_countries_handles_blank_spaces_and_duplicates() -> None:
    assert parse_countries(None) == []
    assert parse_countries("") == []
    assert parse_countries(" EU , 한국,EU ") == ["EU", "한국"]


# ---- 한 건 ---------------------------------------------------------------------------------


def test_korea_prohibited_only() -> None:
    entry = one([row("벤조일퍼옥사이드", "Benzoyl peroxide", proh="EU,한국")])

    assert entry.korea_prohibited is True
    assert entry.korea_limited is False
    assert entry.prohibited_countries == ["EU", "한국"]
    assert entry.limited_countries == []
    assert entry.names_en == ["Benzoyl peroxide"]


def test_korea_limited_only() -> None:
    entry = one([row("글리세린", limit="한국")])

    assert entry.korea_prohibited is False
    assert entry.korea_limited is True


def test_not_regulated_in_korea() -> None:
    entry = one([row("어떤성분", proh="EU", limit="일본")])

    assert entry.korea_prohibited is False
    assert entry.korea_limited is False


def test_korea_substring_in_other_country_name_is_not_korea() -> None:
    """나라 이름은 토큰 단위로 비교한다. 문자열 포함 검사를 쓰지 않는다."""
    entry = one([row("어떤성분", proh="한국어권")])

    assert entry.korea_prohibited is False


def test_name_is_cleaned() -> None:
    entry = one([row("테트라보론 하이드레이트 \n", proh="EU")])

    assert entry.name_ko == "테트라보론 하이드레이트"


# ---- 중복 이름 합치기 ----------------------------------------------------------------------


def test_duplicate_names_are_merged_by_union() -> None:
    """실제 데이터: 같은 이름이 행마다 나라 목록을 나눠 갖는다."""
    entry = one(
        [
            row("5-아미노-6-클로로-o-크레솔", "5-amino-6-chloro-o-cresol", proh="한국"),
            row("5-아미노-6-클로로-o-크레솔", "5-Amino-6-Chloro-o-Cresol", limit="EU,한국"),
        ]
    )

    assert entry.korea_prohibited is True
    assert entry.korea_limited is True  # 94개 이름이 이런 식으로 금지·제한 양쪽에 있다
    assert entry.prohibited_countries == ["한국"]
    assert entry.limited_countries == ["EU", "한국"]
    assert entry.names_en == ["5-amino-6-chloro-o-cresol", "5-Amino-6-Chloro-o-Cresol"]
    assert entry.source_row_count == 2


def test_names_differing_only_by_trailing_space_are_merged() -> None:
    entry = one(
        [
            row("사바딜라 (씨)", "A", proh="EU"),
            row("사바딜라 (씨) ", "A", proh="한국"),
        ]
    )

    assert entry.prohibited_countries == ["EU", "한국"]
    assert entry.names_en == ["A"]


def test_different_names_stay_separate_and_order_is_stable() -> None:
    entries = build_regulation_entries([row("나", proh="EU"), row("가", proh="한국")])

    assert [e.name_ko for e in entries] == ["나", "가"]  # 처음 나온 순서


def test_blank_name_row_is_rejected() -> None:
    import pytest

    with pytest.raises(ValueError):
        build_regulation_entries([row("  ", proh="EU")])


def test_entries_have_unique_ids() -> None:
    entries = build_regulation_entries([row("가", proh="EU"), row("나", proh="EU"), row("가")])

    assert len({e.id for e in entries}) == len(entries) == 2
