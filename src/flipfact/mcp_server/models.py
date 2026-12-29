"""MCP 도구의 응답 모양 (ADR-046). 판정은 하지 않고 기존 결과를 옮겨 담는다.

`source_id`는 공식 자료를 가리킬 때만 채운다. 못 찾은 결과에는 지어 넣지 않고 `data`(어떤 자료에서
찾지 못했는지)를 함께 낸다.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from flipfact.agent.models import DISCLAIMER
from flipfact.recall.matcher import RecallResult
from flipfact.regulation.models import TokenStatus, Violation
from flipfact.service.compare import CompareResult
from flipfact.service.models import AllergyItem
from flipfact.service.wardrobe import WardrobeReport


class DataBasis(BaseModel):
    """이 응답이 기준으로 삼은 자료."""

    source: str
    snapshot: str  # 원료성분정보 수집일 (YYYYMMDD)
    notice_no: str
    effective_date: str


class Knowledge(BaseModel):
    source_id: str  # 지식 chunk id
    section: str
    text: str
    urls: list[str]


class IngredientMatch(BaseModel):
    input: str
    ingredient_id: str | None
    source_id: str | None  # 성분 마스터 레코드 (= ingredient_id)
    name_ko: str | None
    stage: str
    uncertain: bool
    candidates: list[str] = []  # 불확실할 때의 후보 이름. 판정이 아니다


class CheckedIngredient(BaseModel):
    input: str
    status: TokenStatus
    ingredient_id: str | None
    reason: str | None
    candidates: list[str]
    violations: list[Violation]  # 각 항목이 source_id·고시 번호·시행일을 가진다
    knowledge: list[Knowledge]


class _Response(BaseModel):
    data: DataBasis
    medical_notice: str | None = None
    disclaimer: str = DISCLAIMER


class NormalizeResponse(_Response):
    ingredients: list[IngredientMatch]


class CheckResponse(_Response):
    summary: str
    ingredients: list[CheckedIngredient]
    allergies: list[AllergyItem]
    notes: list[str]  # 임신·수유와 알레르기 안내 문장 (웹 화면과 같다)


class KnowledgeResponse(_Response):
    status: Literal["found", "no_evidence", "not_identified"]
    message: str
    ingredient: IngredientMatch
    candidates: list[str] = []
    knowledge: list[Knowledge] = []


class RoutineResponse(_Response):
    report: WardrobeReport


class CompareResponse(CompareResult):
    data: DataBasis


class RecallResponse(BaseModel):
    """회수 자료는 성분 자료와 출처·수집일이 달라 `DataBasis`를 쓰지 않는다."""

    source: str
    scope: str  # 무엇을 담고 있고 무엇을 뜻하지 않는지. 결과와 상관없이 항상 낸다
    message: str
    available: bool
    snapshot: str
    total: int
    open_count: int
    result: RecallResult | None
    medical_notice: str | None = None
    disclaimer: str = DISCLAIMER
