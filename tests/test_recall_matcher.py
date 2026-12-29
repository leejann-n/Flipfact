"""회수 이력 품목명 조회의 테스트. 업체·제품 이름은 가상이다."""

from datetime import date

import pytest

from flipfact.ingest.recalls import RecallRecord
from flipfact.recall.matcher import NO_HISTORY_NOTE, check_recall, name_key

TODAY = date(2026, 12, 29)


def record(item: str, company: str = "가상화장품", end: str = "20291231") -> RecallRecord:
    return RecallRecord(
        source_id=f"RC-{item}",
        company=company,
        item_name=item,
        reason="품질부적합",
        command_date="20261101",
        open_end_date=end,
        make_no="A1",
        note="",
    )


RECORDS = [record("달빛 수분 크림"), record("달빛 샴푸")]


def found(query: str, records=RECORDS) -> list[str]:  # type: ignore[no-untyped-def]
    result = check_recall(query, records, snapshot="20261229", today=TODAY)
    return [c.record.item_name for c in result.candidates]


def test_key_ignores_spacing_symbols_case_and_volume() -> None:
    assert name_key("[50 mL] Moon-light 크림 (50g)") == name_key("moonlight크림")


def test_volume_is_removed_but_a_product_number_stays() -> None:
    assert name_key("립 오일 04") != name_key("립 오일 05")


def test_spacing_and_volume_differences_are_found() -> None:
    assert found("달빛수분크림 150ml") == ["달빛 수분 크림"]


def test_one_typo_is_found() -> None:
    assert found("달빛 수분 크린") == ["달빛 수분 크림"]


def test_company_name_in_front_is_ignored() -> None:
    assert found("가상화장품 달빛 샴푸") == ["달빛 샴푸"]


def test_unrelated_name_is_not_found() -> None:
    assert found("햇살 선크림") == []


def test_expired_history_is_not_returned() -> None:
    assert found("달빛 샴푸", [record("달빛 샴푸", end="20261228")]) == []


def test_empty_query_finds_nothing() -> None:
    assert found("  (50ml) ") == []


def test_result_always_says_the_basis_date_and_that_no_history_is_not_safety() -> None:
    for query in ("달빛 샴푸", "햇살 선크림"):
        result = check_recall(query, RECORDS, snapshot="20261229", today=TODAY)
        assert "2026-12-29" in result.message
        assert NO_HISTORY_NOTE in result.message
        assert "회수된 제품입니다" not in result.message


@pytest.mark.parametrize("query", ["!!!", "美白クリーム", "50ml"])
def test_a_name_with_nothing_to_compare_is_not_reported_as_searched(query: str) -> None:
    result = check_recall(query, [], snapshot="20261229", today=date(2026, 12, 29))

    assert "조회하지 못했습니다" in result.message and "찾지 못했습니다" not in result.message
