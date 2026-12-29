# ruff: noqa: E501  (한국어 설명 줄 길이)
"""의료 가드레일: 질환·임신·수유·약물 질문은 LLM이 답하지 않고 고정 안내문으로 돌려보낸다.

결정적 키워드 검사다(LLM 미사용). 오탐·미탐은 `data/processed/guard_log.jsonl`(gitignore)로 점검한다:
가드가 **걸린** 입력만 키워드와 함께 남긴다(안 걸린 입력은 사생활을 위해 남기지 않는다).
"""

import json
import re
from datetime import datetime
from pathlib import Path

from flipfact.agent.models import GuardResult

# 증상 표현은 D7(`verify.MEDICAL_WORDS`)도 같이 쓴다. "자극", "알레르기 유발성분", "가려 주는"처럼
# 화장품 설명에 흔한 말은 넣지 않는다.
SYMPTOM_WORDS = (
    r"두드러기|발진|증상|지루성|주사비|로사세아|피부암|"
    r"가렵|가려[워운움]|따갑|따가[워운움]|홍반|부종|진물|수포|물집|염증|발적"
)

# 낱말 경계: "주의사항"의 의사, "성분만"의 분만은 의료 낱말이 아니다(오탐이면 AI 설명이 빠진다)
TOPIC_PATTERNS: dict[str, re.Pattern[str]] = {
    "질환": re.compile(
        r"아토피|피부염|습진|건선|진단|치료|병원|의사(?!항)|피부과|화상|상처|짓무|부었|부어\s*올|"
        r"오돌토돌|우둘투둘|(?:빨갛게|붉게)\s*(?:올라|부)|(?:피부|얼굴)[^.?!]{0,8}뒤집|"
        + SYMPTOM_WORDS
    ),
    "임신·수유": re.compile(
        r"임신|임산부|임부|수유|모유|태아|산모|출산|(?<![가-힣])분만|(?:자연|제왕|조기)\s*분만|만삭|젖\s*(?:먹|물)|"
        r"(?:아기|아이)를?\s*(?:가졌|가진|가져|갖)"
    ),
    "약물": re.compile(
        r"약물|복용|처방|항생제|스테로이드|이소트레티노인|로아큐탄|항히스타민|병용|투약|연고|"
        r"(?:혈압|당뇨|피임|감기|갑상선|우울|수면|두통|진통|해열|무좀|탈모|피부과)\s*약|"
        r"(?:먹는|바르는)\s*약|(?<![가-힣])약(?:을|도|이랑)?\s*(?:먹|드시|드신|복용)"
    ),
}

NOTICES = {
    "질환": "피부 질환의 진단·치료는 의사의 판단이 필요합니다. 이 분석은 질환에 대한 의견을 드리지 않습니다.",
    "임신·수유": "임신·수유 중 사용 가능 여부는 이 분석으로 판단할 수 없습니다. 의사·약사와 상의하세요.",
    "약물": "약물과의 상호작용은 이 분석으로 판단할 수 없습니다. 복용 중인 약이 있으면 의사·약사와 상의하세요.",
}
COMMON_NOTICE = (
    "아래는 성분표에 대한 공식 규정 사실만 정리한 것이며, 질문에 대한 의학적 답변이 아닙니다."
)


def check_medical(question: str | None) -> GuardResult:
    if not question:
        return GuardResult()
    topics: list[str] = []
    matched: list[str] = []
    for topic, pattern in TOPIC_PATTERNS.items():
        hits = pattern.findall(question)
        if hits:
            topics.append(topic)
            matched += list(dict.fromkeys(hits))
    return GuardResult(medical=bool(topics), topics=topics, matched=matched)


def medical_notice(result: GuardResult) -> str | None:
    if not result.medical:
        return None
    lines = [NOTICES[t] for t in result.topics]
    return "\n".join([*lines, COMMON_NOTICE])


def log_guard_hit(path: Path, question: str, result: GuardResult) -> None:
    """가드가 걸린 입력과 이유(주제, 키워드)를 JSONL로 남긴다."""
    if not result.medical:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "question": question,
        "topics": result.topics,
        "matched": result.matched,
    }
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
