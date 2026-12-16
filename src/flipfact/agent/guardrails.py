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

TOPIC_PATTERNS: dict[str, re.Pattern[str]] = {
    "질환": re.compile(
        r"아토피|피부염|습진|건선|지루성|주사비|로사세아|두드러기|발진|피부암|진단|치료|증상|병원|의사"
    ),
    "임신·수유": re.compile(r"임신|임산부|수유|모유|태아|산모"),
    "약물": re.compile(
        r"약물|복용|처방|항생제|스테로이드|이소트레티노인|항히스타민|병용|투약|연고"
    ),
}

NOTICES = {
    "질환": "피부 질환의 진단·치료는 의사의 판단이 필요하다. 이 분석은 질환에 대한 의견을 주지 않는다.",
    "임신·수유": "임신·수유 중 사용 가능 여부는 이 분석으로 판단할 수 없다. 의사·약사와 상의한다.",
    "약물": "약물과의 상호작용은 이 분석으로 판단할 수 없다. 복용 중인 약이 있으면 의사·약사와 상의한다.",
}
COMMON_NOTICE = (
    "아래는 성분표에 대한 공식 규정 사실만 정리한 것이며, 질문에 대한 의학적 답변이 아니다."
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
