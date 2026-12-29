"""낱말 경계: "주의사항"의 "의사", "성분만"의 "분만"은 의료 낱말이 아니다.

가드에 걸리면 분석 경로에서 AI 설명이 통째로 빠지므로 오탐은 답을 막는다.
"""

import pytest

from flipfact.agent.guardrails import check_medical
from flipfact.router.models import RouteContext
from flipfact.router.rules import route_by_rules


@pytest.mark.parametrize(
    "question",
    [
        "주의사항 알려줘",
        "유의사항이 뭐야",
        "문의사항 있어요",
        "이 성분만 빼면 되나요",
        "수분만 보충하면 돼?",
        "유분만 많은 것 같아",
        "일부분만 발라도 돼?",
    ],
)
def test_a_word_inside_another_word_is_not_medical(question: str) -> None:
    assert not check_medical(question).medical


@pytest.mark.parametrize(
    ("question", "topic"),
    [
        ("의사에게 물어봐야 해?", "질환"),
        ("의사 처방 없이 써도 돼?", "질환"),
        ("분만 후에 써도 돼?", "임신·수유"),
        ("자연분만 했는데 발라도 돼?", "임신·수유"),
        ("곧 분만인데 괜찮아?", "임신·수유"),
    ],
)
def test_the_medical_words_themselves_still_match(question: str, topic: str) -> None:
    assert topic in check_medical(question).topics


@pytest.mark.parametrize("question", ["페녹시에탄올 주의사항 알려줘", "이 성분만 빼면 되나요"])
def test_the_rules_router_keeps_sending_these_to_qa(question: str) -> None:
    """전에는 가드 오탐 덕분에 Q&A로 갔다. 고친 뒤 "지원하지 않는 요청"이 되면 안 된다."""
    assert route_by_rules(question, RouteContext()).intent == "qa"
