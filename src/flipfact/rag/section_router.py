"""질문이 어느 섹션을 묻는지 낱말 규칙으로 알아낸다. (LLM 없음, ADR-017 보강)

왜 필요한가: 성분 id로만 거르면, 지식 문서가 비워 둔 섹션(기능·적합 피부)을 물어도 같은 성분의 다른
섹션 chunk가 의미상 가장 가까운 것으로 올라온다. 이는 엉뚱한 근거를 가져오는 것이다. 질문이 묻는
섹션을 알면 그 섹션으로 거르고, 섹션에 chunk가 없으면 결과가 비어 기권(근거 없음)이 된다.
규칙은 단순하다: 섹션마다 대표 낱말 패턴을 두고, **정확히 한 섹션만 걸릴 때** 그 섹션을 돌려준다.
아무것도 안 걸리거나 둘 이상 걸리면 None이다(섹션으로 거르지 않고 성분으로만 검색한다).
한계: 낱말에 없는 표현은 놓치고(그러면 기권하지 못하고 다른 섹션 근거가 나온다), 낱말이 우연히
들어간 질문은 잘못 거를 수 있다. `기능성`처럼 다른 뜻의 낱말은 패턴에서 뺀다.
"""

import re

SECTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "function": re.compile(r"기능(?!성)|효능|효과|역할|배합\s*목적|목적으로|무슨\s*일|하는\s*일"),
    "skin_fit": re.compile(
        r"피부\s*타입|피부\s*유형|피부에|피부\s*고민|지성|건성|민감성|복합성|적합|맞나|맞아"
    ),
    "definition": re.compile(r"뭘로|무엇에서|어디서\s*얻|기원|정의|뭐야|어떤\s*원료"),
    "regulation": re.compile(r"사용\s*한도|사용기준|얼마까지|몇\s*퍼센트|최대로|한도"),
    "caution": re.compile(r"주의|조심|못\s*쓰|쓰면\s*안|조건|예외"),
}


def route_section(query: str) -> str | None:
    found = [name for name, pattern in SECTION_PATTERNS.items() if pattern.search(query)]
    return found[0] if len(found) == 1 else None
