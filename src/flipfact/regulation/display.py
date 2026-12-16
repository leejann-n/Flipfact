"""규정 정보를 사람이 읽는 문구로 바꾸는 표시용 함수. 판정에 쓰지 않고 원문 필드는 바꾸지 않는다."""

import re

from flipfact.regulation.models import MatchedBy

# 어떻게 별표 항목에 닿았는가. 영어 코드(name, cas ...) 대신 이유를 설명할 수 있는 한국어 문구다.
MATCHED_BY_LABEL: dict[MatchedBy, str] = {
    "name": "성분표의 이름이 별표 항목 이름과 일치",
    "cas": "성분표에 적힌 CAS 번호가 별표 항목의 CAS 번호와 일치",
    "group_stem": "별표의 '및 그 염류' 군 항목 이름과 일치",
    "group_salt": "염 형태로 보여 별표의 군 항목에 해당할 가능성",
    "family": "계열명이라 그 계열의 규칙 후보로 보임",
    "master_synonym": "성분 마스터의 이명·영문명이 별표 항목 이름과 일치",
    "normalization_cas": "정규화한 성분의 CAS 번호가 별표 항목의 CAS 번호와 일치",
    "normalization_name": "정규화한 성분의 표준명이 별표 항목 이름과 일치",
}
_LEADING_MARK = re.compile(r"^\s*[.·•]\s*")


def display_limit(limit_raw: str) -> str:
    """사용한도 원문의 줄머리 점과 줄바꿈을 정리해 한 줄로 보여 준다(원문은 그대로 둔다)."""
    lines = [_LEADING_MARK.sub("", line).strip() for line in limit_raw.splitlines()]
    return " / ".join(line for line in lines if line)


def annex_label(annex: int, category: str) -> str:
    """별표 번호와 (별표 2의) 분류. 예: `별표 2(자외선 차단)`. 별표 1은 분류가 없다."""
    return f"별표 {annex}({category})" if annex == 2 and category else f"별표 {annex}"
