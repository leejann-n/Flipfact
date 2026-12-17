from pathlib import Path

import pytest

from flipfact.ingest.products import load_available_records
from flipfact.normalize.parser import parse_ingredients

PRODUCTS_DIR = Path("data/raw/products")


def texts(raw: str) -> list[str]:
    return [t.text for t in parse_ingredients(raw)]


def test_splits_on_commas_and_drops_empty_tokens() -> None:
    assert texts("정제수, 글리세린,, 부틸렌글라이콜, ") == ["정제수", "글리세린", "부틸렌글라이콜"]


@pytest.mark.parametrize(
    "name", ["1,2-헥산다이올", "황산톨루엔-2,5-디아민", "1,3-부틸렌글라이콜", "2,3-Butanediol"]
)
def test_comma_between_digits_is_part_of_the_name(name: str) -> None:
    assert texts(f"정제수, {name}, 글리세린") == ["정제수", name, "글리세린"]


def test_comma_glued_without_space_still_splits_before_a_digit_name() -> None:
    assert texts("글리세린,1,2-헥산다이올") == ["글리세린", "1,2-헥산다이올"]


def test_concentration_in_parentheses_is_separated() -> None:
    [token] = parse_ingredients("나이아신아마이드(2%)")
    assert (token.text, token.concentration) == ("나이아신아마이드", "2%")


def test_ppm_concentration_with_inner_comma_and_star_mark() -> None:
    """이니스프리 원문: `홍차추출물(4,762 ppm)*`. 괄호 안 쉼표로 쪼개지면 안 된다."""
    [token] = parse_ingredients("홍차추출물(4,762 ppm)*")
    assert token.text == "홍차추출물"
    assert token.concentration == "4,762 ppm"
    assert token.marks == "*"


def test_star_mark_without_concentration() -> None:
    [token] = parse_ingredients("콩폴리펩타이드*")
    assert (token.text, token.marks) == ("콩폴리펩타이드", "*")


def test_parentheses_that_are_not_concentration_stay_in_the_name() -> None:
    [token] = parse_ingredients("Parfum (Fragrance, Aroma)")
    assert token.text == "Parfum (Fragrance, Aroma)"
    assert token.concentration is None


def test_newline_inside_a_korean_word_is_joined() -> None:
    """이니스프리 원문: 쉼표로 나뉜 목록인데 단어 한가운데서 줄이 바뀐다 (`나이아신아마\\n이드`)."""
    tokens = parse_ingredients("정제수, 프로판다이올, 나이아신아마\n이드, 1,2-헥산다이올")
    assert [t.text for t in tokens] == [
        "정제수",
        "프로판다이올",
        "나이아신아마이드",
        "1,2-헥산다이올",
    ]
    assert [t.had_linebreak for t in tokens] == [False, False, True, False]


def test_newline_after_a_comma_is_just_whitespace() -> None:
    assert texts("정제수,\n글리세린,\n부틸렌글라이콜") == ["정제수", "글리세린", "부틸렌글라이콜"]


def test_newline_between_english_words_becomes_a_space() -> None:
    assert texts("Sodium\nHyaluronate, Aqua") == ["Sodium Hyaluronate", "Aqua"]


def test_newline_is_a_separator_when_the_list_has_no_commas() -> None:
    assert texts("정제수\n글리세린\n부틸렌글라이콜") == ["정제수", "글리세린", "부틸렌글라이콜"]


def test_slash_without_spaces_stays_one_name_and_keeps_alternatives() -> None:
    [token] = parse_ingredients("water/eau")
    assert token.text == "water/eau"
    assert token.alternatives == ("water", "eau")


def test_slash_inside_a_korean_name_is_not_a_separator() -> None:
    assert texts("병풀꽃/잎/줄기추출물, 알지닌/라이신폴리펩타이드*") == [
        "병풀꽃/잎/줄기추출물",
        "알지닌/라이신폴리펩타이드",
    ]


def test_spaced_slash_and_middle_dot_are_separators() -> None:
    assert texts("정제수 / 글리세린 · 부틸렌글라이콜") == ["정제수", "글리세린", "부틸렌글라이콜"]


def test_middle_dot_inside_a_name_is_kept() -> None:
    assert texts("티트리·로즈마리추출물") == ["티트리·로즈마리추출물"]


def test_open_beauty_facts_typos_are_not_repaired() -> None:
    """OBF 원문의 오탈자·마침표·붙은 각주는 파서가 고치지 않는다. 고치는 일은 정규화의 몫이다."""
    raw = "water/eau, polyquaterni - um-6, alcohol denat., Parfum. [PR-0003707]"
    assert texts(raw) == [
        "water/eau",
        "polyquaterni - um-6",
        "alcohol denat.",
        "Parfum. [PR-0003707]",
    ]


def test_multi_part_dye_keeps_part_labels() -> None:
    raw = (
        "제1제 정제수, 변성알코올, 황산톨루엔-2,5-디아민| "
        "제2제 정제수, 하이드로젠퍼옥사이드| 제3제(컨디셔닝제) 정제수, 세트리모늄클로라이드"
    )
    tokens = parse_ingredients(raw)
    assert [(t.part, t.text) for t in tokens] == [
        ("제1제", "정제수"),
        ("제1제", "변성알코올"),
        ("제1제", "황산톨루엔-2,5-디아민"),
        ("제2제", "정제수"),
        ("제2제", "하이드로젠퍼옥사이드"),
        ("제3제(컨디셔닝제)", "정제수"),
        ("제3제(컨디셔닝제)", "세트리모늄클로라이드"),
    ]


def test_indexes_are_sequential_and_raw_is_kept() -> None:
    tokens = parse_ingredients("정제수, 나이아신아마이드(2%)")
    assert [t.index for t in tokens] == [0, 1]
    assert tokens[1].raw == "나이아신아마이드(2%)"


def test_every_collected_product_parses_into_clean_tokens() -> None:
    records = load_available_records(PRODUCTS_DIR)  # 브랜드 원문은 로컬 전용이라 CI에는 영문만 있다
    assert records
    for record in records:
        tokens = parse_ingredients(record.raw_text)
        assert tokens, record.product_id
        assert all("\n" not in t.text and t.text == t.text.strip() and t.text for t in tokens)


def test_leading_star_mark_is_separated() -> None:
    """아로마티카 원문: 각주 표시가 앞에 붙는다 (`*리모넨`)."""
    [token] = parse_ingredients("*리모넨")
    assert (token.text, token.marks) == ("리모넨", "*")


def test_aromatica_style_list_without_spaces() -> None:
    raw = "정제수,로즈마리잎오일(4,630ppm),덱스판테놀,1,2-헥산다이올,에탄올,*리모넨"
    tokens = parse_ingredients(raw)
    assert [t.text for t in tokens] == [
        "정제수",
        "로즈마리잎오일",
        "덱스판테놀",
        "1,2-헥산다이올",
        "에탄올",
        "리모넨",
    ]
    assert tokens[1].concentration == "4,630ppm"


def test_bare_number_in_parentheses_is_part_of_the_name_not_a_concentration() -> None:
    """`적색104호의(1)`의 (1)은 이름의 일부다. 농도는 단위(%, ppm 등)가 붙어야 농도로 본다."""
    [token] = parse_ingredients("적색104호의(1)")
    assert (token.text, token.concentration) == ("적색104호의(1)", None)


@pytest.mark.parametrize(
    "heading",
    [
        "[전성분] ",
        "【전성분】",
        "[ 전 성분 ]\n",
        "전성분: ",
        "전성분 : ",
        "전성분\n",
        "모든 성분: ",
        "[성분] ",
        "Ingredients: ",
        "[INGREDIENTS] : ",
    ],
)
def test_list_heading_is_not_part_of_the_first_name(heading: str) -> None:
    """라벨 사진의 OCR 결과에는 머리말이 함께 읽힌다. 첫 성분 이름에 붙으면 매칭이 어긋난다."""
    tokens = parse_ingredients(f"{heading}정제수, 글리세린")

    assert [t.text for t in tokens] == ["정제수", "글리세린"]
    assert tokens[0].raw == "정제수"


def test_brackets_that_are_not_a_list_heading_are_kept() -> None:
    assert texts("[비타민 콤플렉스] 정제수, 글리세린") == ["[비타민 콤플렉스] 정제수", "글리세린"]


def test_a_period_that_ends_the_list_is_dropped_from_the_last_name_only() -> None:
    tokens = parse_ingredients("alcohol denat., Potassium Sorbate. ")

    assert [t.text for t in tokens] == ["alcohol denat.", "Potassium Sorbate"]
    assert tokens[-1].raw == "Potassium Sorbate."  # 원문 조각은 남긴다


def test_a_lone_period_after_the_list_is_not_a_token() -> None:
    assert texts("정제수, 글리세린, .") == ["정제수", "글리세린"]


def test_heading_and_final_period_together_with_dye_parts() -> None:
    tokens = parse_ingredients("[전성분] 제1제 정제수, 변성알코올| 제2제 정제수, 과산화수소수*.")

    assert [(t.part, t.text) for t in tokens] == [
        ("제1제", "정제수"),
        ("제1제", "변성알코올"),
        ("제2제", "정제수"),
        ("제2제", "과산화수소수"),
    ]
    assert tokens[-1].marks == "*"
