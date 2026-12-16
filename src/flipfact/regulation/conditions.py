"""별표 1(금지) 항목 중 **조건부 금지**를 가려낸다. (결정적 규칙, LLM 없음)

별표 1의 일부 항목은 이름에 조건이나 예외가 붙어 있다.
예: `과산화물가가 10mmol/L을 초과하는 ...`, `2급 아민함량이 0.5%를 초과하는 ...`,
`디에칠렌글라이콜(다만, 비의도적 잔류물로서 0.1% 이하인 경우는 제외)`.
각주로 예외를 두기도 한다(`[별표 2] 염모제 성분에서 정한 기준에 적합한 경우는 제외`).
전성분표에는 과산화물가·아민 함량·잔류량이 없어서 이런 항목은 "확인된 금지"가 아니라
**"조건부 금지, 전성분표로 판단 불가"**로 알린다.

판별은 별표 원문의 낱말에 기댄 단순 규칙이다. 낱말이 없는 조건은 놓치고(확인된 금지로 보인다),
조건이 아닌 설명(예: 정의 속의 `이하`)에 낱말이 있으면 조건부로 본다. 후자는 안전한 쪽의 오류다.
"""

import re

from flipfact.regulation.index import RuleRecord

CONDITION_CUES = re.compile(
    r"과산화물가|함량이|함량을|함유하고|함유한|초과하는|초과하여|미만|이상|이하|다만|제외|경우|정제하지|정제되지"
    r"|로서만|까지\s*사용"  # 사용 범위를 이름에 적은 항목(메탄올: 변성제로서만 알콜 중 5%까지 사용)
)
MAX_CONDITION_LENGTH = 240


def condition_parts(rule: RuleRecord) -> list[str]:
    """조건부 금지 항목의 조건 문구 조각들(조건 낱말이 있는 이름, 각주 원문). 공백만 정리한다."""
    if rule.annex != 1:
        return []
    parts = []
    if CONDITION_CUES.search(rule.name):
        parts.append(re.sub(r"\s+", " ", rule.name).strip())
    parts += [re.sub(r"\s+", " ", note).strip() for note in rule.footnote_texts]
    return parts


def prohibition_condition(rule: RuleRecord) -> str | None:
    """조건부 금지 항목이면 별표 원문의 조건 문구(이름 전체 또는 각주)를, 아니면 None을 돌려준다."""
    parts = condition_parts(rule)
    if not parts:
        return None
    return " / ".join(parts)[:MAX_CONDITION_LENGTH]
