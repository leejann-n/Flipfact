# ruff: noqa: E501  (한국어 설명 줄 길이)
"""분석 에이전트가 모듈 경계를 넘겨 주고받는 데이터 (ARCHITECTURE의 Evidence·Claim·AnalysisReport).

근거 id는 `R1`(규정)·`K1`(지식)처럼 짧게 붙인다. LLM이 긴 고시 문자열을 베끼다 틀리지 않게 하고,
verify가 "그 id가 실제 근거 목록에 있는가"를 결정적으로 검사할 수 있게 한다.
"""

from typing import Literal

from pydantic import BaseModel, Field

from flipfact.analyze import Analysis

Polarity = Literal["positive", "caution", "info"]
# 규정 근거의 확신도. confirmed: 이름·CAS로 확정, conditional: 확정이지만 조건부 금지(조건은 판단 불가),
# possible: 해당 가능성(확인 필요). D8이 possible 근거를 인용한 문장에 확인 필요 표현을 요구한다.
Confidence = Literal["confirmed", "conditional", "possible"]
SourceType = Literal["regulation", "knowledge"]
ClaimOrigin = Literal["llm", "fixed"]

DISCLAIMER = (
    "이 분석은 공식 자료(식품의약품안전처 고시, 원료성분정보)에 근거한 정보이며 의학적 진단이 아닙니다. "
    "피부 질환이나 임신·수유와 관련된 판단은 의사·약사 등 전문가와 상의하세요."
)


class EvidenceItem(BaseModel):
    """LLM에게 주는 근거 하나. 코드가 도구 결과로 만든다."""

    id: str  # R1, K1 ...
    source_type: SourceType
    ingredient: str  # 성분표의 토큰 표기
    text: str  # LLM이 쓸 수 있는 사실 문장 (공식 필드를 그대로 옮긴 것)
    source_ref: str  # 고시 source_id 또는 지식 chunk id
    url: str | None = None
    confidence: Confidence | None = None  # 규정 근거만. 지식 근거는 None


class DraftClaim(BaseModel):
    """LLM이 구조화 출력으로 내는 문장 하나."""

    text: str
    polarity: Polarity
    source_ids: list[str]


class DraftOutput(BaseModel):
    claims: list[DraftClaim]


class Claim(BaseModel):
    """리포트에 실리는 문장. `origin`이 fixed이면 코드가 만든 고정 문장이다."""

    text: str
    polarity: Polarity
    source_ids: list[str]
    origin: ClaimOrigin = "llm"


class GuardResult(BaseModel):
    medical: bool = False
    topics: list[str] = Field(default_factory=list)  # 질환 / 임신·수유 / 약물
    matched: list[str] = Field(default_factory=list)  # 걸린 키워드 (오탐 점검용)


class AnalysisReport(BaseModel):
    analysis: Analysis  # 결정적 섹션: 규정 판정, 검사하지 못한 토큰(후보), 공식 근거 없음
    evidence: list[EvidenceItem]
    claims: list[Claim]
    uncertainty_notes: list[str] = Field(default_factory=list)
    guard: GuardResult = Field(default_factory=GuardResult)
    medical_notice: str | None = None
    profile_notes: list[str] = Field(
        default_factory=list
    )  # 사용자가 표시한 프로필(임신·수유, 알레르기)에 대한 안내. 판정이 아니다
    disclaimer: str = DISCLAIMER
