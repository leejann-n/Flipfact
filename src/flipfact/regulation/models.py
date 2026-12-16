"""규정 검사가 주고받는 데이터 모델."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from flipfact.normalize.models import MatchResult

# confirmed: 별표 이름·CAS가 일치(근거 있는 판정).
# conditional: 별표 1의 조건부 금지 항목에 해당하나 조건(과산화물가·아민 함량 등)을
#   전성분표로 알 수 없다.
# possible: 계열명·염류 형태·불확실한 정규화 등으로 해당할 가능성이 있다(확정 아님).
# no_hit: 별표에서 찾지 못했다(안전하다는 뜻이 아니다).
# out_of_scope: 색소처럼 별표 1·2의 검사 범위 밖이다(색소 고시 소관).
# unchecked: 검사하지 못했다(파싱 실패).
TokenStatus = Literal["confirmed", "conditional", "possible", "no_hit", "out_of_scope", "unchecked"]
ViolationType = Literal["prohibited", "restricted"]  # 별표 1 금지, 별표 2 제한
MatchedBy = Literal[
    "cas",
    "name",
    "group_stem",
    "group_salt",
    "family",
    "master_synonym",
    "normalization_cas",
    "normalization_name",
]


class TokenInput(BaseModel):
    """검사할 원문 토큰 하나. 파서 결과와 (있으면) 정규화 결과를 함께 받는다."""

    model_config = ConfigDict(frozen=True)

    raw: str
    parse_error: bool = False  # 파서가 제대로 자르지 못한 토큰 (검사하지 못한다)
    match: MatchResult | None = None  # 보조 경로(마스터 CAS)용. 없어도 이름·CAS 판정은 한다


class Violation(BaseModel):
    """토큰 하나가 별표의 어느 규칙에 해당하는가. 근거(고시명·별표·기준일·source_id)를 담는다."""

    model_config = ConfigDict(frozen=True)

    type: ViolationType
    status: Literal["confirmed", "possible"]
    conditional: bool = False  # 조건부 금지 항목인가 (조건은 `condition_text`)
    condition_text: str | None = None  # 조건부 금지의 별표 원문 조건 문구
    matched_by: MatchedBy
    matched_detail: str  # 어떤 근거로 맞았나 (예: name(exact), CAS 56-81-5, family rose ketones)
    rule_id: str
    rule_name: str
    limit_raw: str | None = None
    limit_percent: float | None = None
    condition: str | None = None  # 별표 비고(예: 기타 제품에는 사용금지)
    footnotes: tuple[str, ...] = ()  # 각주 표시가 붙은 항목의 각주 원문(예외 조건)
    uncertainty: str | None = None  # 사람이 알아야 할 한계
    source_id: str
    law_name: str
    notice_no: str
    effective_date: str
    annex: int
    category: str


class TokenResult(BaseModel):
    raw: str
    status: TokenStatus
    violations: list[Violation] = Field(default_factory=list)
    reason: str | None = None  # unchecked·no_hit의 이유
    # 불확실한 정규화로 검사하지 못한 토큰의 후보 성분 이름. 참고용이며 규정 판정이 아니다.
    candidates: list[str] = Field(default_factory=list)
    identified: bool | None = (
        None  # no_hit일 때 정규화가 성분을 식별했는가 (정규화 결과가 없으면 None)
    )


class CheckReport(BaseModel):
    tokens: list[TokenResult]

    def count(self, status: TokenStatus) -> int:
        return sum(1 for token in self.tokens if token.status == status)

    @property
    def violations(self) -> list[Violation]:
        return [v for token in self.tokens for v in token.violations]

    def summary(self) -> str:
        """한 줄 요약. "금지 성분 없음"이라고 단정하지 않는다."""
        unidentified = sum(1 for t in self.tokens if t.status == "no_hit" and t.identified is False)
        return (
            f"별표에서 확인된 금지·제한 성분 토큰 {self.count('confirmed')}개, "
            f"조건부 금지(조건은 전성분표로 판단 불가) {self.count('conditional')}개, "
            f"해당 가능성 {self.count('possible')}개, "
            f"검사하지 못한 토큰 {self.count('unchecked')}개, "
            f"별표 1·2 검사 범위 밖(색소) {self.count('out_of_scope')}개, "
            f"별표에서 찾지 못한 토큰 {self.count('no_hit')}개"
            f"(그중 성분을 식별하지 못한 것 {unidentified}개). "
            "찾지 못했다는 것이 안전하다는 뜻은 아니다."
        )
