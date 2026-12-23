# ruff: noqa: E501  (한국어 설명 줄 길이)
"""그래프 상태. 모든 노드가 읽고 쓰는 하나의 공유 데이터다. 노드는 바꾼 필드만 돌려준다."""

from typing import TypedDict

from PIL import Image

from flipfact.agent.models import AnalysisReport, Claim, EvidenceItem, GuardResult
from flipfact.agent.verify import Issue
from flipfact.analyze import Analysis
from flipfact.normalize.models import MatchResult
from flipfact.normalize.parser import IngredientToken


class AgentState(TypedDict, total=False):
    run_id: str  # 실행 하나를 구분한다(호출 기록·verify 로그와 이어 보려고)
    text: str  # 입력 성분표. 사진이면 extract가 OCR로 읽어 채운다
    image: Image.Image  # 입력 사진(텍스트 대신). OCR 엔진이 읽는다
    question: str | None  # 사용자의 추가 질문(선택). 의료 가드가 본다
    guard: GuardResult
    tokens: list[IngredientToken]  # extract
    matches: list[MatchResult]  # normalize
    analysis: Analysis  # check_rules → retrieve
    evidence: list[EvidenceItem]  # retrieve: LLM이 쓸 수 있는 근거 전부
    claims: list[Claim]  # draft_report: 현재 초안
    issues: list[Issue]  # verify
    feedback: list[str]  # 재작성 때 draft에 붙이는 검증 피드백
    attempts: int  # draft를 몇 번 불렀나
    notes: list[str]  # 리포트의 uncertainty_notes가 될 기록
    llm_failed: bool  # draft에서 LLM이 거부·잘림·예산 초과로 실패했다
    llm_unavailable: bool  # 그중 API가 호출을 받아 주지 않은 경우(한도·크레딧·키·네트워크)
    report: AnalysisReport
