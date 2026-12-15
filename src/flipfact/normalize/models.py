"""정규화 매처가 주고받는 데이터 모델."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

Stage = Literal["exact", "fuzzy", "embedding", "none"]


class MatchResult(BaseModel):
    """원문 하나를 마스터 성분에 연결한 결과.

    `ingredient_id`가 None이면 어느 단계에서도 못 찾은 것이다(stage='none').
    `is_uncertain`은 "찾았지만 믿기 어렵다"는 표시다. 예: 같은 키에 성분이 여럿이라 하나를 골랐다,
    점수가 임계값 근처다. 사람이나 후속 단계가 한 번 더 보라는 신호이고, 정답 여부와는 별개다.
    """

    model_config = ConfigDict(frozen=True)

    raw: str
    ingredient_id: str | None
    stage: Stage
    score: float
    is_uncertain: bool = False
    alternative_ids: tuple[str, ...] = ()  # 같은 근거로 일치한 다른 성분(모호할 때만)
    matched_via: str = ""  # name | alias | inci (정확 일치) 또는 단계별 설명
