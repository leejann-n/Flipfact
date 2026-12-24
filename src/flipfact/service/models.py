"""분석 서비스가 API·UI와 주고받는 데이터."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from flipfact.agent.models import AnalysisReport
from flipfact.personalize.allergy import AllergyStatus

# full: LLM 설명까지. deterministic: LLM 없이 코드가 만든 고정 섹션과 근거 목록만 (비용 0)
Mode = Literal["full", "deterministic"]


class Profile(BaseModel):
    """사용자가 표시하는 간단한 프로필. 피부 타입 개인화는 하지 않는다(Phase 08)."""

    pregnant_or_nursing: bool = False
    allergies: list[str] = Field(default_factory=list)  # 피하고 싶은 성분 이름


class AllergyItem(BaseModel):
    """알레르기 이름 하나의 판정 (ADR-044의 네 상태). 화면 문장과 상태를 함께 넘긴다."""

    allergy: str
    status: AllergyStatus
    message: str
    token_text: str | None = None  # found·uncertain일 때 성분표의 해당 이름
    unidentified_count: int = 0  # 성분으로 확인하지 못한 항목 수


class AnalysisRequest(BaseModel):
    text: str | None = None
    image_bytes: bytes | None = None  # 업로드 원본. 서버에 저장하지 않고 메모리에서만 쓴다
    question: str | None = None  # 의료 가드가 보는 추가 질문
    profile: Profile = Field(default_factory=Profile)
    mode: Mode = "full"


class ProgressEvent(BaseModel):
    """노드 하나가 끝났다는 알림. 화면의 진행 단계 표시와 SSE의 한 줄이 된다."""

    kind: Literal["progress"] = "progress"
    node: str
    label: str
    attempt: int | None = None  # 설명 쓰기·근거 검증의 몇 번째 시도인지


class ResultEvent(BaseModel):
    kind: Literal["result"] = "result"
    report: AnalysisReport
    degraded_reason: str | None = None  # 한도나 API 장애 때문에 LLM 설명 없이 낸 경우의 이유 코드


class InvalidRequestError(Exception):
    """잘못된 입력. `code`는 API의 통일된 에러 형식에서 그대로 쓴다."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
