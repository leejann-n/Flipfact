"""OCR 글에서 성분 이름을 뽑고, 읽지 못했다는 설명을 걸러내는 규칙 테스트."""

from flipfact.ocr.ingredients import drop_unreadable, ingredient_names, read_ingredients


def test_clean_list_is_kept_as_is() -> None:
    kept, dropped = drop_unreadable(["정제수", "글리세린", "1,2-헥산다이올"])

    assert kept == ["정제수", "글리세린", "1,2-헥산다이올"]
    assert dropped == 0


def test_explanations_the_model_wrote_instead_of_ingredients_are_dropped() -> None:
    # dev에서 b가 못 읽을 때 낸 문장들(ADR-032 실행 기록)
    names = [
        "정제수",
        "[이하 판독 불가]  더 정확하게 옮기려면 전성분 부분",
        "초점을 맞춰",
        "빛 반사 없이 다시 찍어 주시면 전성분을 그대로 옮겨 적겠습니다",
        "목록이 흐려서 글자를 정확히 옮길 수 없습니다. 흐릿한",
        "요청하신 대로 한국어 목록만 옮깁니다",
    ]

    kept, dropped = drop_unreadable(names)

    assert kept == ["정제수"]
    assert dropped == 5


def test_names_the_model_marked_as_unreadable_are_dropped() -> None:
    names = [
        "글리세린",
        "글리세릴[판독 어려움]레이트",
        "[?]오일(50 %)",
        "[?]",
        "쌀[판독 어려움]토인",
    ]

    kept, dropped = drop_unreadable(names)

    assert kept == ["글리세린"]
    assert dropped == 4


def test_english_refusals_are_dropped() -> None:
    kept, dropped = drop_unreadable(["AQUA", "The text is illegible", "Please retake the photo"])

    assert kept == ["AQUA"]
    assert dropped == 2


def test_real_ingredient_names_with_similar_words_survive() -> None:
    names = ["판테놀", "시어버터", "하이알루로닉애씨드", "Reflect Silica", "CI 77891"]

    kept, dropped = drop_unreadable(names)

    assert kept == names
    assert dropped == 0


def test_read_ingredients_reports_how_many_were_dropped() -> None:
    result = read_ingredients("전성분: 정제수, 글리세린, [판독 불가], 다시 찍어 주세요")

    assert result.names == ["정제수", "글리세린"]
    assert result.dropped == 2
    assert result.text == "정제수, 글리세린"


def test_read_ingredients_of_a_refusal_has_no_names() -> None:
    result = read_ingredients("사진이 흐려서 옮길 수 없습니다. 다시 찍어 주세요.")

    assert result.names == []
    assert result.text == ""


def test_ingredient_names_is_still_the_function_the_evaluation_used() -> None:
    assert ingredient_names("*리모넨, 토코페롤\n* 아미노산 콤플렉스 300ppm 함유") == [
        "리모넨",
        "토코페롤",
    ]
