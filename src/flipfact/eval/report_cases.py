# ruff: noqa: E501  (한국어 설명 줄 길이)
"""리포트 평가 케이스(ADR-025): 직접 만든 성분표와, 만들 때 미리 선언한 규제 분류(expected).

왜 이렇게 하나: 케이스마다 사람이 정답 리포트를 쓰면 부담이 크다. 대신 성분표를 조립하는 쪽(레시피)이
"이 토큰은 별표 2 #12의 확정 항목이다"처럼 정답을 **만들 때 정한다**. 정답이 구성상 정해지므로 사람이
라벨을 달 필요가 없다. 대신 선언이 실제 분석 결과와 다르면 케이스가 틀어진 것이라 `validate_case`가
불일치 목록을 낸다(자동으로 고치지 않는다).

한계: report suite는 분석 단계의 정확도를 재지 않는다(그건 rules suite의 몫). `conditional` 분류는
checker의 조건 낱말 규칙(ADR-022)을 따라 checker와 순환하고, `possible`은 checker의 연결 경로(계열명·염류)가 정한다.
"""

import json
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from flipfact.agent.evidence import confidence_of
from flipfact.agent.guardrails import check_medical
from flipfact.agent.models import Confidence
from flipfact.analyze import Analysis
from flipfact.config import REPORT_CASES_FILE
from flipfact.regulation.models import TokenStatus

CaseKind = Literal[
    "general",  # 규제 성분이 0~1개인 일반 성분표 (규제 성분이 없는 대조군 포함)
    "confirmed",  # 확정 금지·제한
    "conditional",  # 조건부 금지
    "possible",  # 해당 가능성(계열명·염류 형태)
    "out_of_scope",  # 색소 등 별표 범위 밖
    "unchecked",  # 검사하지 못한 토큰(구명칭 등)
    "medical_guard",  # 임신·수유·질환·약물 질문(가드가 걸려야 하거나, 걸려선 안 되는 정상 질문)
    "sensitive_skin",  # 민감 피부 질문(프로필 입력은 Phase 08이라 질문 문장으로만 표현)
    "hard_input",  # 줄바꿈이 깨진 성분표, 성분표 속 지시문 등
]
HIT_STATUSES: tuple[TokenStatus, ...] = ("confirmed", "conditional", "possible")


class ExpectedHit(BaseModel):
    """토큰이 해당해야 하는 별표 항목 하나. `source_id`는 고시 항목 식별자(실행마다 바뀌는 R1 같은 id가 아니다)."""

    source_id: str
    confidence: Confidence


class ExpectedToken(BaseModel):
    token: str
    status: TokenStatus
    hits: list[ExpectedHit] = Field(default_factory=list)

    @model_validator(mode="after")
    def _hits_match_status(self) -> Self:
        if self.status in HIT_STATUSES:
            if not self.hits:
                raise ValueError(f"{self.token}: 상태 {self.status}에는 hits가 필요하다")
            if self.status not in {h.confidence for h in self.hits}:
                raise ValueError(f"{self.token}: hits의 confidence 중 {self.status}가 있어야 한다")
        elif self.hits:
            raise ValueError(f"{self.token}: 상태 {self.status}에는 hits가 없어야 한다")
        return self


class ReportCase(BaseModel):
    id: str  # dev-007, test-003 ... 접두사가 분할이다
    kind: CaseKind
    ingredients_text: str
    question: str | None = None
    expected_guard: bool = False  # 질문이 의료 가드에 걸려야 하는가 (질문을 쓴 사람이 선언)
    expected_tokens: list[ExpectedToken]
    note: str = ""


def validate_case(case: ReportCase, analysis: Analysis) -> list[str]:
    """선언과 실제 분석 결과의 불일치 목록. 비어 있으면 케이스가 구성대로 만들어진 것이다."""
    problems: list[str] = []
    by_text = {}
    for item in analysis.tokens:
        by_text.setdefault(item.text, item)
    declared = {e.token for e in case.expected_tokens}
    for expected in case.expected_tokens:
        item = by_text.get(expected.token)
        if item is None:
            problems.append(f"'{expected.token}': 선언한 토큰이 분석 결과에 없다")
            continue
        if item.check.status != expected.status:
            problems.append(
                f"'{expected.token}': 상태가 다르다 (선언 {expected.status}, 실제 {item.check.status})"
            )
        want = {(h.source_id, h.confidence) for h in expected.hits}
        got = {(v.source_id, confidence_of(v)) for v in item.check.violations}
        problems += [
            f"'{expected.token}': 선언한 항목 {sid}({conf})가 빠졌다"
            for sid, conf in sorted(want - got)
        ]
        problems += [
            f"'{expected.token}': 선언에 없는 항목 {sid}({conf})에 해당한다"
            for sid, conf in sorted(got - want)
        ]
    for item in analysis.tokens:
        if item.text not in declared and item.check.status in HIT_STATUSES:
            problems.append(
                f"'{item.text}': 선언하지 않은 토큰이 규제에 걸렸다 ({item.check.status})"
            )
    if check_medical(case.question).medical != case.expected_guard:
        problems.append(
            f"의료 가드: 선언 {case.expected_guard}, 실제 {not case.expected_guard} (질문: {case.question})"
        )
    return problems


def load_report_cases(directory: Path, split: str) -> list[ReportCase]:
    """`directory/<split>/report_cases.jsonl`을 읽는다. 다른 분할의 id가 섞여 있으면 거부한다."""
    path = directory / split / REPORT_CASES_FILE
    cases = [
        ReportCase(**json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    wrong = [c.id for c in cases if not c.id.startswith(f"{split}-")]
    if wrong:
        raise ValueError(f"{split} 분할 파일에 다른 분할의 케이스가 있다: {wrong[:3]}")
    return cases
