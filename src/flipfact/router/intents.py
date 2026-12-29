"""사용자 질문의 의도 라벨. 설명은 평가 문장을 쓰는 사람에게도 그대로 보인다."""

from typing import Literal, get_args

Intent = Literal["analyze", "compare", "recall", "routine", "qa", "unsupported"]
INTENTS: tuple[Intent, ...] = get_args(Intent)

DESCRIPTIONS: dict[Intent, str] = {
    "analyze": "성분표(전성분) 하나를 분석·점검해 달라는 요청",
    "compare": "두 제품(성분표 두 개)의 차이를 비교해 달라는 요청",
    "recall": "어떤 제품이 회수·판매중지된 이력이 있는지 묻는 것",
    "routine": "여러 제품·성분을 함께 쓸 때의 조합·순서·사용 간격을 묻는 것",
    "qa": "성분 하나나 직전 분석 결과에 대한 질문 (규정, 주의사항, 근거. 임신·질환·약 질문 포함)",
    "unsupported": "이 서비스가 하지 않는 것 (제품 추천, 가격·구매처, 화장품과 무관한 말 등)",
}
