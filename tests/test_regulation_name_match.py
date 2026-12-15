"""규정 성분명 비교 규칙 테스트. 예시는 실제 데이터에서 확인한 쌍이다."""

import pytest

from flipfact.regulation.name_match import (
    MatchLevel,
    english_key,
    group_stem,
    name_keys,
    simple_key,
    split_examples,
    strip_trailing_parenthesis,
    variant_key,
)


def matches(a: str, b: str, level: MatchLevel) -> bool:
    return bool(name_keys(a, level) & name_keys(b, level))


def test_exact_ignores_whitespace_case_and_fullwidth() -> None:
    assert simple_key("Ｃｈｌｏｒｏ　xylenol ") == "chloroxylenol"
    assert matches("클로로자이레놀 ", "클로로 자이레놀", MatchLevel.EXACT)


def test_exact_does_not_bridge_spelling_variants() -> None:
    assert not matches("메칠렌글라이콜", "메틸렌글라이콜", MatchLevel.EXACT)


@pytest.mark.parametrize(
    "annex, api",
    [
        ("메칠렌글라이콜", "메틸렌글라이콜"),
        ("2,4-디아미노-5-메칠페네톨", "2,4-다이아미노-5-메틸페네톨"),
        ("트리에탄올아민", "트라이에탄올아민"),
        ("니트로벤젠", "나이트로벤젠"),
        ("히드록시벤조모르폴린", "하이드록시벤조모르폴린"),
        ("4-니트로비페닐", "4 - 나이트로비페닐"),
    ],
)
def test_variant_bridges_spelling_and_punctuation(annex: str, api: str) -> None:
    assert matches(annex, api, MatchLevel.VARIANT)


def test_variant_keeps_different_substances_apart() -> None:
    assert not matches("메칠렌글라이콜", "에틸렌글라이콜", MatchLevel.VARIANT)
    assert variant_key("2,3-나프탈렌디올") != variant_key("1,7-나프탈렌디올")


def test_group_suffix_is_stripped_only_at_group_level() -> None:
    assert not matches("스파르테인 및 그 염류", "스파르테인", MatchLevel.VARIANT)
    assert matches("스파르테인 및 그 염류", "스파르테인", MatchLevel.GROUP)


def test_group_stem_does_not_eat_the_whole_name() -> None:
    assert group_stem("염류") == "염류"
    assert group_stem("스파르테인및그염류") == "스파르테인"


def test_examples_in_parentheses_become_extra_names() -> None:
    base, examples = split_examples("니트로스아민류(예 : 니트로소디프로필아민, 디메칠니트로소아민)")

    assert base == "니트로스아민류"
    assert examples == ["니트로소디프로필아민", "디메칠니트로소아민"]
    assert matches(
        "니트로스아민류(예 : 니트로소디프로필아민, 디메칠니트로소아민)",
        "나이트로소다이프로필아민",
        MatchLevel.GROUP,
    )


def test_short_keys_are_dropped() -> None:
    assert name_keys("납", MatchLevel.VARIANT) == set()  # 한 글자는 우연히 겹치기 쉽다
    assert name_keys("붕산", MatchLevel.EXACT) == {"붕산"}


def test_english_key_requires_letters() -> None:
    assert english_key("Chloroxylenol") == "chloroxylenol"
    assert english_key("Coco alkyl dimethyl benzyl ammonium chloride") == (
        "cocoalkyldimethylbenzylammoniumchloride"
    )
    assert english_key("2,4-디아미노") is None


def test_variant_key_is_idempotent_for_modern_spelling() -> None:
    """현행 표기를 다시 바꾸면 "아아이소"처럼 되어 옛 표기와 어긋난다. (실제 오류였다)"""
    assert variant_key("아이소프로판올") == variant_key("이소프로판올")
    assert "아아" not in variant_key("아이소프로투론")
    for text in ["아이소프로필", "다이메틸", "트라이에탄올아민", "나이트로벤젠", "이소프로필"]:
        assert variant_key(variant_key(text)) == variant_key(text)


@pytest.mark.parametrize(
    "annex, api",
    [
        (
            "3-(4-이소프로필페닐)-1,1-디메칠우레아(이소프로투론)",
            "3-(4-아이소프로필페닐)-1,1-다이메틸우레아(아이소프로투론)",
        ),
        ("니트록솔린", "나이트록솔린"),
        ("치오아세타마이드", "티오아세타마이드"),
        ("테르피놀렌", "터피놀렌"),
        ("솔벤트블루 35", "솔벤트청색35호"),
        ("에이치시 자색 No. 1", "에치씨자색1호"),
    ],
)
def test_variant_bridges_more_real_pairs(annex: str, api: str) -> None:
    assert matches(annex, api, MatchLevel.VARIANT)


def test_dye_numbers_stay_distinct() -> None:
    assert not matches("솔벤트블루 35", "솔벤트청색36호", MatchLevel.VARIANT)
    assert not matches("에이치시 황색 No. 3", "에치씨황색11호", MatchLevel.VARIANT)


def test_trailing_parenthesis_is_ignored_only_at_group_level() -> None:
    assert strip_trailing_parenthesis("6-메칠쿠마린(6-MC)") == "6-메칠쿠마린"
    assert strip_trailing_parenthesis("괄호없음") == "괄호없음"
    assert not matches("6-메칠쿠마린(6-MC)", "6-메틸쿠마린", MatchLevel.VARIANT)
    assert matches("6-메칠쿠마린(6-MC)", "6-메틸쿠마린", MatchLevel.GROUP)
    assert matches(
        "비스(클로로메칠)에텔(옥시비스[클로로메탄])", "비스(클로로메틸)에터", MatchLevel.GROUP
    )
