# ruff: noqa: E501  (한국어 정규식 줄 길이)
"""(C) 규칙 라우터: 낱말 규칙으로 의도를 고른다. LLM을 쓰지 않는다. 규칙은 dev 평가셋으로만 고친다.

위에서부터 먼저 맞는 규칙이 이긴다.
"""

import re

from flipfact.agent.guardrails import check_medical
from flipfact.router.intents import Intent
from flipfact.router.models import Route, RouteContext

_RECALL = re.compile(
    r"회수|리콜|recall|판매\s*(중지|중단|금지|정지|막)|걸린\s*적|행정\s*처분|반품\s*수거|중단\s*(됐|된|되)",
    re.IGNORECASE,
)
_RULES: tuple[tuple[Intent, re.Pattern[str]], ...] = (
    ("recall", _RECALL),
    (
        "unsupported",
        re.compile(
            r"추천\s*(해|좀|부탁|받)|추천$|가격|최저가|얼마(야|에|임|예요|에요)|어디서\s*(사|살|파|구매)|구매처|할인|세일|배송"
        ),
    ),
    (
        "compare",
        re.compile(
            r"비교|차이|둘\s*중|\bvs\b|뭐가\s*(더|달|다른|빠)|어느\s*(게|쪽|것|제품)|겹치|똑같|같은(가|건|지)|나란히|들어간\s*쪽|적은\s*(거|것|쪽)|A\s*:.*B\s*:",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
    (
        "routine",
        re.compile(
            r"같이|함께|동시에|순서|먼저|다음에\s*(바|발)|하고\s*나서|있다가|바르고|올려도|간격|며칠|주기|번갈아|섞|겹쳐|덧발|레이어|병행|조합|루틴|어느\s*단계|(아침|낮).*(저녁|밤)"
        ),
    ),
    (
        "analyze",
        re.compile(
            r"분석|점검|검사해|체크|훑어|전성분|성분표|스캔|뒷면|아래\s*목록|뭐\s*들었|성분\s*적어|^.*정제수"
        ),
    ),
    (
        "qa",
        re.compile(
            r"써도|괜찮|안전|위험|주의|규정|한도|금지|제한|부작용|자극|따가|알레르기|성분|농도|기준|설명|몸에|왜|근거|출처|뭐야|뭔가요|무엇"
        ),
    ),
)
# "주의사항"·"성분만"은 의료 낱말이 아니지만 성분에 대한 질문이라 Q&A로 보낸다
_ALSO_QA = re.compile(r"의사항|분만")
_LIST_ITEMS = 3  # 쉼표로 이만큼 나열되면 전성분을 붙여 넣은 것으로 본다
_RECALL_TAIL = re.compile(
    r"(이|가|은|는|도)?\s*(혹시|지금)?\s*(" + _RECALL.pattern + r").*$", re.IGNORECASE | re.DOTALL
)


def _intent(text: str) -> Intent:
    pasted = text.count(",") >= _LIST_ITEMS - 1
    for intent, pattern in _RULES:
        if intent == "analyze" and pasted:
            return "analyze"
        if pattern.search(text):
            return intent
    if pasted:
        return "analyze"
    medical = check_medical(text).medical
    return "qa" if medical or _ALSO_QA.search(text) else "unsupported"


def _product_name(text: str) -> str:
    """회수를 묻는 말 앞부분을 품목명으로 본다."""
    return _RECALL_TAIL.sub("", text).strip(" ,.?!")


def route_by_rules(text: str, context: RouteContext) -> Route:
    intent = _intent(text)
    return Route(intent=intent, product_name=_product_name(text) if intent == "recall" else "")
