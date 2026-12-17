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


def test_spaced_out_korean_heading_with_colon() -> None:
    text = (
        "사용법 : 바릅니다\n성    분 : 정제수, 글리세린\n*사용 전에 반드시 사용방법을 확인하십시오."
    )

    assert names(text) == ["정제수", "글리세린"]


def test_a_word_ending_in_seongbun_is_not_a_heading() -> None:
    text = "주요성분: 홍삼\n전성분: 정제수"

    assert names(text) == ["정제수"]


def test_middle_dot_lists_are_split_like_comma_lists() -> None:
    text = "성 분 : 정제수·글리세린・1,2-헥산다이올•하이드로제네이\n티드레시틴·향료"

    assert names(text) == [
        "정제수",
        "글리세린",
        "1,2-헥산다이올",
        "하이드로제네이티드레시틴",
        "향료",
    ]


def test_a_single_middle_dot_inside_a_comma_list_stays() -> None:
    assert names("정제수, 병풀잎·줄기추출물, 향료") == ["정제수", "병풀잎·줄기추출물", "향료"]


def test_drug_facts_label_keeps_active_and_inactive_ingredients() -> None:
    text = "\n".join([
        "Drug Facts", "Active ingredient (w/w)", "Purpose", "Homosalate 8%", "Zinc oxide 7.5%",
        "Sun protectant/", "Warnings For external use only.", "Directions", "Apply as needed.",
        "Inactive ingredients / Ingrédients inactifs", "Aqua, Glycerin,", "Carbomer.",
    ])  # fmt: skip

    section = extract_ingredient_section(text)

    assert section.startswith("Homosalate 8%, Zinc oxide 7.5%, Aqua, Glycerin,")
    assert "Warnings" not in section and "Purpose" not in section


def test_inactive_heading_without_actives_is_enough() -> None:
    section = extract_ingredient_section("Other text\nInactive ingredients: Aqua, Glycerin")

    assert section == "Aqua, Glycerin"
