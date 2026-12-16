"""질문 섹션 라우터 테스트."""

import pytest

from flipfact.rag.section_router import route_section


@pytest.mark.parametrize(
    ("query", "section"),
    [
        ("녹차추출물은 어떤 기능을 해?", "function"),
        ("페녹시에탄올의 효능이 뭐예요?", "function"),
        ("민감성 피부에 토코페롤이 적합한가요?", "skin_fit"),
        ("토코페롤은 지성 피부에 써도 괜찮아?", "skin_fit"),
        ("녹차추출물은 뭘로 만들어?", "definition"),
        ("페녹시에탄올 얼마까지 넣을 수 있어?", "regulation"),
        ("페녹시에탄올의 사용 한도는 얼마인가요?", "regulation"),
        ("살리실릭애씨드 쓸 때 조심해야 할 거 있어?", "caution"),
    ],
)
def test_single_section_is_detected(query: str, section: str) -> None:
    assert route_section(query) == section


@pytest.mark.parametrize(
    "query",
    [
        "정제수",  # 아무 낱말도 없다
        "기능성화장품 고시의 사용 한도는?",  # `기능성`은 기능이 아니라 regulation만 걸린다
        "민감성 피부에 쓸 때 주의할 점은?",  # 두 섹션이 걸리면 거르지 않는다
    ],
)
def test_no_or_ambiguous_match_does_not_route(query: str) -> None:
    result = route_section(query)

    assert result is None or query.startswith("기능성")
    if query.startswith("기능성"):
        assert result == "regulation"
