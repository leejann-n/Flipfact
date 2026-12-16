"""지식 claim을 만드는 문장 틀(template) 전체 목록. (ADR-013)

claim은 LLM이 쓴 요약이 아니라 **공식 자료의 필드 값을 아래 틀의 `{슬롯}`에 끼워** 만든 문장이다.
따라서 의미가 왜곡될 수 있는 곳은 틀의 고정 문구뿐이고, 끼워 넣은 값은 코드로 원본과 대조한다.
(`rag/verify.py`의 `verify_template_values`). 틀을 바꾸면 사람 확인(ADR-013)을 다시 거친다.
값은 공백 덩어리를 한 칸으로 줄이는 것 말고는 바꾸지 않는다.
"""

import re
from typing import NamedTuple


class Template(NamedTuple):
    id: str
    section: str
    text: str  # 슬롯은 {이름}
    slots: dict[str, str]  # 슬롯 -> 값을 가져오는 출처 필드 설명


LAW = "「{law_name}」"
TEMPLATES: tuple[Template, ...] = (
    Template(
        "definition",
        "definition",
        "식약처 원료성분정보는 {name_ko}의 기원·정의를 다음과 같이 적는다: {origin_definition}",
        {
            "name_ko": "성분 마스터 한글명",
            "origin_definition": "API 기원 및 정의(ORIGIN_MAJOR_KOR_NAME)",
        },
    ),
    Template(
        "annex1_listed",
        "regulation",
        LAW + " 별표 1(사용할 수 없는 원료)에 '{rule_name}' 항목이 있다.",
        {"law_name": "고시명", "rule_name": "별표 1 항목 이름"},
    ),
    Template(
        "annex1_condition",
        "caution",
        "별표 1 '{rule_name}' 항목에는 조건 또는 예외가 붙어 있다: {condition_text}",
        {
            "rule_name": "별표 1 항목 이름",
            "condition_text": "조건 낱말이 있는 항목 이름 전체 및/또는 각주 원문(' / '로 연결)",
        },
    ),
    Template(
        "annex2_limit",
        "regulation",
        LAW + " 별표 2(사용상의 제한이 필요한 원료) '{rule_name}' 항목은 "
        "사용한도를 '{limit_raw}'로 정한다.",
        {
            "law_name": "고시명",
            "rule_name": "별표 2 항목 이름",
            "limit_raw": "별표 2 사용한도 원문",
        },
    ),
    Template(
        "annex2_listed",
        "regulation",
        LAW + " 별표 2(사용상의 제한이 필요한 원료)에 '{rule_name}' 항목이 있다.",
        {"law_name": "고시명", "rule_name": "별표 2 항목 이름"},
    ),
    Template(
        "annex2_note",
        "caution",
        "별표 2 '{rule_name}' 항목의 단서: {note_raw}",
        {"rule_name": "별표 2 항목 이름", "note_raw": "별표 2 단서(note) 원문"},
    ),
    Template(
        "annex2_footnote",
        "caution",
        "별표 2 '{rule_name}' 항목의 각주: {footnote_text}",
        {"rule_name": "별표 2 항목 이름", "footnote_text": "별표 2 각주 원문"},
    ),
)
BY_ID = {t.id: t for t in TEMPLATES}
_SLOT = re.compile(r"\{(\w+)\}")


def render(template_id: str, **values: str) -> str:
    return BY_ID[template_id].text.format(**values)


def pattern(template: Template) -> re.Pattern[str]:
    """틀에서 값을 거꾸로 뽑는 정규식. 고정 문구는 그대로, 슬롯은 `(?P<이름>.+?)`."""
    parts = _SLOT.split(template.text)
    regex = "".join(
        f"(?P<{part}>.+?)" if i % 2 else re.escape(part) for i, part in enumerate(parts)
    )
    return re.compile(regex, re.DOTALL)


def extract(text: str) -> tuple[Template, dict[str, str]] | None:
    """claim 문장이 어느 틀에서 나왔는지와 끼워 넣은 값을 돌려준다. 어느 틀과도 안 맞으면 None."""
    for template in TEMPLATES:
        found = pattern(template).fullmatch(text)
        if found:
            return template, found.groupdict()
    return None
