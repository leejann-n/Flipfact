"""예시 리포트의 입력(스펙)과 저장 형식. 생성 조건을 리포트와 함께 저장해 점검할 수 있게 한다."""

from __future__ import annotations

from pydantic import BaseModel, Field

from flipfact import config
from flipfact.agent.models import AnalysisReport
from flipfact.service.models import Profile


class DemoSpec(BaseModel):
    """예시 하나를 만드는 입력. 성분 목록은 **직접 구성한 가상 목록**이다(특정 제품이 아니다)."""

    id: str
    order: int
    title: str
    focus: list[str]  # 이 예시가 보여 주려는 기능 (화면 설명용)
    text: str
    profile: Profile = Field(default_factory=Profile)
    question: str | None = None


class GenerationInfo(BaseModel):
    """이 리포트를 어떤 조건에서 만들었는지. 데이터가 바뀌었는지 비교하는 기준이기도 하다."""

    model: str
    judge_model: str
    draft_prompt: str
    verify_prompt: str
    commit_sha: str  # 만든 시점의 코드 커밋
    git_dirty: bool  # 커밋되지 않은 변경이 있었는가 (있으면 SHA만으로 재현할 수 없다)
    data_snapshot: str  # 원료성분정보·규제정보 수집일 (YYYYMMDD)
    notice_no: str
    effective_date: str
    generated_on: str  # YYYY-MM-DD
    cost_usd: float  # 이 예시 하나를 만드는 데 든 추정 비용
    llm_calls: int
    content_sha256: str  # 입력+리포트 본문의 해시 (`integrity.py`)
    hash_basis: str  # "generated"(생성 직후 계산) 또는 "backfilled 날짜"(나중에 채움)


class DemoRequest(BaseModel):
    """예시를 만들 때 실제로 넣은 입력."""

    text: str
    profile: Profile
    question: str | None = None


class DemoExample(BaseModel):
    id: str
    order: int
    title: str
    focus: list[str]
    label: str = config.DEMO_LABEL  # 화면에 항상 함께 보이는 문구
    request: DemoRequest
    report: AnalysisReport
    generation: GenerationInfo
