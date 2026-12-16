"""지식 claim이 출처 자료와 맞는지 기계로 대조한다. (Phase 03 K4, ADR-013)

`evidence_locator` 끝의 표시로 출처 레코드를 찾는다.
`[rule:<별표 항목 id>]`, `[ingredient:<id>.origin_definition]` 두 가지다.
대조하는 것(의미가 맞는지는 판단하지 못한다. 그건 K5 사람 표본 검수가 한다):
- 출처 레코드를 찾을 수 있는가
- claim의 숫자(`20%`, `0.5`, `12.7` 등)가 출처 레코드나 틀 문구(고시명·별표 위치)에 있는가
- claim이 작은따옴표로 인용한 이름·한도가 출처 레코드에 그대로 있는가
- 출처 원본 파일의 sha256이 목록과 같은가는 `scripts/raw_manifest.py verify`가 한다
원문 복사 비율 검사는 하지 않는다. 출처가 구조화된 공공 자료(필드 값)라 값 인용이 의도이기 때문이다.
웹 페이지 출처를 쓰게 되면 그때 비율 검사를 추가한다.
"""

import re
from collections.abc import Mapping

from pydantic import BaseModel

from flipfact.rag.knowledge import KnowledgeClaim, KnowledgeDoc
from flipfact.regulation.index import RuleRecord

LOCATOR_TAG = re.compile(r"\[(rule|ingredient):([^\]]+)\]")
QUOTED = re.compile(r"'([^']+)'")
NUMBER = re.compile(r"\d+(?:\.\d+)?")


class SourceProblem(BaseModel):
    claim_id: str
    message: str

    def __str__(self) -> str:
        return f"{self.claim_id}: {self.message}"


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def rule_source_text(rule: RuleRecord) -> str:
    parts = [rule.name, rule.limit_raw, rule.note_raw, *rule.footnote_texts]
    return _squash(" ".join(p for p in parts if p))


def verify_claim(
    item: KnowledgeClaim,
    name_ko: str,
    rules: Mapping[str, RuleRecord],
    definitions: Mapping[str, str | None],
) -> list[SourceProblem]:
    claim = item.claim
    tag = LOCATOR_TAG.search(claim.evidence_locator)
    if tag is None:
        return [
            SourceProblem(claim_id=item.claim_id, message="evidence_locator에 출처 표시가 없음")
        ]
    kind, key = tag.groups()
    if kind == "rule":
        rule = rules.get(key)
        source = rule_source_text(rule) if rule else None
        frame = f"{rule.law_name} {rule.notice_no} {rule.effective_date}" if rule else ""
    else:
        ingredient_id = key.split(".")[0]
        source = _squash(definitions.get(ingredient_id) or "") or None
        frame = ""
    if source is None:
        return [SourceProblem(claim_id=item.claim_id, message=f"출처 레코드를 찾지 못함: {key}")]

    problems: list[SourceProblem] = []
    text = _squash(claim.text)
    haystack = f"{source} {frame} {name_ko} {claim.evidence_locator} {claim.source_title}"
    for quoted in QUOTED.findall(text):
        if _squash(quoted) not in source:
            problems.append(
                SourceProblem(claim_id=item.claim_id, message=f"인용이 출처에 없음: {quoted[:40]}")
            )
    # 숫자는 출처 레코드·틀 문구·성분 이름·위치 표시 중 어디에든 있어야 한다.
    known_numbers = set(NUMBER.findall(haystack))  # 글자 일부가 아니라 숫자 덩어리로 비교한다
    for number in sorted(set(NUMBER.findall(text))):
        if number not in known_numbers:
            problems.append(
                SourceProblem(claim_id=item.claim_id, message=f"숫자가 출처에 없음: {number}")
            )
    return problems


def verify_docs(
    docs: list[KnowledgeDoc],
    rules: Mapping[str, RuleRecord],
    definitions: Mapping[str, str | None],
) -> list[SourceProblem]:
    return [
        problem
        for doc in docs
        for item in doc.claims
        for problem in verify_claim(item, doc.name_ko, rules, definitions)
    ]
