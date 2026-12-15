"""규정 성분명 비교 규칙 테스트. 예시는 실제 데이터에서 확인한 쌍이다."""

import pytest

from flipfact.regulation.name_match import (
    MatchLevel,
    english_key,
    group_stem,
    name_keys,
    simple_key,
    split_examples,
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
