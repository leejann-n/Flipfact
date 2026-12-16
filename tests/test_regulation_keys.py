"""규정 검사 이름 키·CAS 처리 테스트."""

import pytest

from flipfact.regulation.keys import (
    exact_key,
    extract_cas_numbers,
    group_stem,
    is_valid_cas,
    variant_key,
)


def test_space_and_hyphen_differences_do_not_matter() -> None:
    # 별표는 "로즈 케톤-3", 마스터·제품은 "로즈케톤-3"
    assert exact_key("로즈 케톤-3") == exact_key("로즈케톤-3")
    assert exact_key("Rose Ketone-3") == exact_key("rose ketone 3") == exact_key("ROSE KETONE–3")


def test_different_numbers_stay_different() -> None:
    assert exact_key("로즈 케톤-3") != exact_key("로즈 케톤-4")
    assert variant_key("트랜스-로즈 케톤-1") != variant_key("시스-로즈 케톤-1")


def test_legacy_names_map_to_current_spelling() -> None:
    assert variant_key("나트륨라우릴설페이트") == variant_key("소듐라우릴설페이트")
    assert variant_key("메칠파라벤") == variant_key("메틸파라벤")
    assert variant_key("칼륨소르베이트") == variant_key("포타슘소르베이트")


def test_current_spelling_is_not_changed_again() -> None:
    # "이소"를 "아이소"로 바꾸는 규칙이 이미 "아이소"인 이름을 "아아이소"로 만들면 안 된다
    assert variant_key("아이소프로필알코올") == variant_key("이소프로필알콜")


def test_dye_number_notation() -> None:
    assert variant_key("솔벤트블루 35") == variant_key("솔벤트청색35호")
    assert variant_key("No. 1") == variant_key("1호")


def test_unrelated_names_do_not_collide() -> None:
    assert variant_key("소듐라우릴설페이트") != variant_key("소듐라우레스설페이트")


def test_group_stem_strips_group_suffix() -> None:
    assert group_stem(variant_key("구아네티딘 및 그 염류"), min_length=3) == variant_key(
        "구아네티딘"
    )
    assert (
        group_stem(variant_key("펜메트라진 및 그 유도체 및 그 염류"), min_length=3) == "펜메트라진"
    )


def test_group_stem_is_none_without_suffix_or_when_stem_too_short() -> None:
    assert group_stem(variant_key("구아네티딘"), min_length=3) is None
    assert group_stem(variant_key("납 및 그 염류"), min_length=3) is None


@pytest.mark.parametrize(
    ("cas", "valid"),
    [("56-81-5", True), ("7732-18-5", True), ("56-81-4", False), ("5681-5", False)],
)
def test_cas_checksum(cas: str, valid: bool) -> None:
    assert is_valid_cas(cas) is valid


def test_extract_cas_numbers_from_text() -> None:
    assert extract_cas_numbers("Glycerin (56-81-5), water 7732-18-5") == ["56-81-5", "7732-18-5"]
    assert extract_cas_numbers("CI 77891") == []
    assert extract_cas_numbers("56-81-4") == []  # 체크섬이 틀리면 CAS로 보지 않는다
    assert extract_cas_numbers("156-81-55") == []  # 더 긴 숫자열의 일부는 CAS가 아니다
