"""API가 돌려주는 데이터. 리포트는 기존 Pydantic 모델(`AnalysisReport`)을 그대로 쓴다."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from flipfact.agent.models import AnalysisReport
from flipfact.service.ingredients import DataInfo
from flipfact.service.limits import Usage
from flipfact.service.models import Mode, Profile


class ErrorBody(BaseModel):
    code: str  # 기계가 읽는 코드 (no_input, photo_daily_limit ...)
    message: str  # 사람이 읽는 한국어 설명


class ErrorResponse(BaseModel):
    """모든 에러 응답의 형식. 상태 코드와 상관없이 같다."""

    error: ErrorBody


class UsageOut(BaseModel):
    """남은 횟수. 서비스의 지출액은 밖에 알리지 않는다."""

    day: str
    daily_remaining: int
    daily_photo_remaining: int
    session_remaining: int | None  # None = 세션 id를 보내지 않아 세션 한도가 없다
    session_photo_remaining: int | None

    @classmethod
    def from_usage(cls, usage: Usage) -> UsageOut:
        return cls(
            day=usage.day,
            daily_remaining=usage.daily_remaining,
            daily_photo_remaining=usage.daily_photo_remaining,
            session_remaining=usage.session_remaining,
            session_photo_remaining=usage.session_photo_remaining,
        )


class AnalyzeResponse(BaseModel):
    report: AnalysisReport
    degraded_reason: str | None = None  # 한도 때문에 AI 설명 없이 낸 경우의 이유 코드
    usage: UsageOut


class AskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    label_text: str | None = None  # 직전에 분석한 성분표. 서버는 저장하지 않는다
    focus: list[str] = Field(default_factory=list, max_length=50)


class CompareBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text_a: str
    text_b: str
    profile: Profile = Profile()


class HealthResponse(BaseModel):
    ask_enabled: bool = False
    compare_enabled: bool = False
    recall_enabled: bool = False
    wardrobe_enabled: bool = False
    status: Literal["ok"] = "ok"
    llm_enabled: bool
    photo_enabled: bool
    data: DataInfo | None = None  # 데이터 기준일 (화면 하단에 표시)


class TextAnalyzeBody(BaseModel):
    """JSON 요청 본문(텍스트 입력). 사진은 멀티파트로만 받는다."""

    model_config = ConfigDict(extra="forbid")

    text: str | None = None
    question: str | None = None
    profile: Profile = Profile()
    mode: Mode = "full"
