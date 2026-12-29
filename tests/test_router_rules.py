"""규칙 라우터(C)의 테스트. 문장은 규칙의 뜻을 보이는 예시이고 평가셋이 아니다."""

import pytest

from flipfact.router.models import RouteContext
from flipfact.router.rules import route_by_rules

EXAMPLES = [
    ("성분 분석 부탁해", "analyze"),
    ("정제수, 글리세린, 나이아신아마이드, 향료", "analyze"),
    ("이 두 제품 차이가 뭐야", "compare"),
    ("맑은 수분크림 회수된 적 있어?", "recall"),
    ("그 로션 판매중지 됐다던데", "recall"),
    ("레티놀이랑 비타민C 같이 써도 돼?", "routine"),
    ("토너랑 에센스 바르는 순서 알려줘", "routine"),
    ("페녹시에탄올 사용 한도가 어떻게 돼?", "qa"),
    ("임신 중인데 써도 괜찮아?", "qa"),
    ("건성 피부 크림 추천해줘", "unsupported"),
    ("오늘 날씨 어때", "unsupported"),
]


@pytest.mark.parametrize(("text", "intent"), EXAMPLES)
def test_example_goes_to_its_intent(text: str, intent: str) -> None:
    assert route_by_rules(text, RouteContext()).intent == intent


def test_recall_keeps_only_the_product_name() -> None:
    route = route_by_rules("맑은 수분크림 회수된 적 있어?", RouteContext())
    assert route.product_name == "맑은 수분크림"
