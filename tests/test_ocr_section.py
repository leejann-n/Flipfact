"""OCR로 읽은 전체 글에서 전성분 구간만 잘라낸다."""

import pytest

from flipfact.normalize.parser import parse_ingredients
from flipfact.ocr.section import extract_ingredient_section


def names(text: str) -> list[str]:
    return [t.text for t in parse_ingredients(extract_ingredient_section(text))]


def test_text_before_the_heading_and_after_the_end_marker_is_dropped() -> None:
    text = "촉촉 토너 200 ml\n[전성분] 정제수, 글리세린, 판테놀\n[사용방법] 적당량을 바릅니다."

    assert names(text) == ["정제수", "글리세린", "판테놀"]


def test_korean_list_wins_over_the_latin_one() -> None:
    text = "INGREDIENTS: Water, Glycerin\n전성분: 정제수, 글리세린"

    assert names(text) == ["정제수", "글리세린"]


def test_latin_list_after_the_korean_one_is_dropped() -> None:
    text = "전성분: 정제수, 글리세린\nIngredients: Water, Glycerin"

    assert names(text) == ["정제수", "글리세린"]


@pytest.mark.parametrize(
    "heading",
    ["Ingredients:", "INGRÉDIENTS :", "Inci :", "Inhaltsstoffe:", "[INGREDIENTS]", "INGREDIENTS\n"],
)
def test_latin_headings(heading: str) -> None:
    text = f"Shower gel 250 ml {heading} Aqua, Glycerin\nMade in France"

    assert names(text) == ["Aqua", "Glycerin"]


def test_chained_multilingual_heading_is_removed_as_a_whole() -> None:
    assert names("Ingredients/Ingrédients: Aqua, Parfum") == ["Aqua", "Parfum"]


def test_the_word_ingredients_in_a_footnote_is_not_a_heading() -> None:
    text = "Inci : Aqua, Cocus nucifera oil*\nWarning: none\n* Ingrédients certifiés bio"

    assert names(text) == ["Aqua", "Cocus nucifera oil"]


def test_active_and_inactive_lists_are_both_kept() -> None:
    text = "Active ingredients: Avobenzone 3%\nInactive ingredients: Water, Glycerin\nWarnings"

    assert names(text) == ["Avobenzone 3%", "Water", "Glycerin"]


@pytest.mark.parametrize("text", ["Aqua, Glycerin, Parfum", "정제수, 글리세린", ""])
def test_a_bare_list_is_returned_unchanged(text: str) -> None:
    assert extract_ingredient_section(text) == text
