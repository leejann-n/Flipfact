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
from collections import Counter
from collections.abc import Mapping

from pydantic import BaseModel

from flipfact.rag.knowledge import KnowledgeClaim, KnowledgeDoc
from flipfact.rag.templates import extract
from flipfact.regulation.conditions import condition_parts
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


def _expected_values(
    template_id: str,
    name_ko: str,
    rule: RuleRecord | None,
    definition: str | None,
    master_name: str | None,
) -> dict[str, set[str]]:
    """슬롯별로 원본 필드에서 나와야 하는 값(공백 정리 후). 허용 값이 여럿일 수 있다(각주)."""
    values: dict[str, set[str]] = {}
    if template_id == "definition":
        values["name_ko"] = {_squash(master_name or "")}
        values["origin_definition"] = {_squash(definition or "")}
        return values
    assert rule is not None
    values["rule_name"] = {_squash(rule.name)}
    values["law_name"] = {rule.law_name}
    values["limit_raw"] = {_squash(rule.limit_raw or "")}
    values["note_raw"] = {_squash(rule.note_raw or "")}
    values["footnote_text"] = {_squash(t) for t in rule.footnote_texts}
    values["condition_text"] = {" / ".join(condition_parts(rule))}
    return values


def verify_template_values(
    docs: list[KnowledgeDoc],
    rules: Mapping[str, RuleRecord],
    definitions: Mapping[str, str | None],
    master_names: Mapping[str, str],
) -> tuple[list[SourceProblem], Counter[str]]:
    """모든 claim이 정해진 틀에서 나왔고, 끼워 넣은 값이 원본 필드와 글자 그대로 같은지 본다.

    claim 문장에서 틀을 거꾸로 맞춰 값을 뽑고(`templates.extract`), 출처 표시가 가리키는 원본
    레코드의 필드와 비교한다. 비교는 공백 덩어리를 한 칸으로 줄인 뒤 완전 일치다.
    """
    problems: list[SourceProblem] = []
    used: Counter[str] = Counter()
    for doc in docs:
        for item in doc.claims:
            found = extract(item.claim.text)
            if found is None:
                problems.append(
                    SourceProblem(claim_id=item.claim_id, message="어느 틀과도 안 맞음")
                )
                continue
            template, values = found
            used[template.id] += 1
            if template.section != item.section:
                problems.append(
                    SourceProblem(claim_id=item.claim_id, message=f"틀 {template.id}의 섹션이 다름")
                )
            tag = LOCATOR_TAG.search(item.claim.evidence_locator)
            if tag is None:
                problems.append(SourceProblem(claim_id=item.claim_id, message="출처 표시 없음"))
                continue
            kind, key = tag.groups()
            rule = rules.get(key) if kind == "rule" else None
            if kind == "rule" and rule is None:
                problems.append(SourceProblem(claim_id=item.claim_id, message=f"규칙 없음: {key}"))
                continue
            ingredient_id = key.split(".")[0] if kind == "ingredient" else None
            expected = _expected_values(
                template.id,
                doc.name_ko,
                rule,
                definitions.get(ingredient_id) if ingredient_id else None,
                master_names.get(ingredient_id) if ingredient_id else None,
            )
            for slot, value in values.items():
                if value not in expected.get(slot, set()):
                    problems.append(
                        SourceProblem(
                            claim_id=item.claim_id,
                            message=f"슬롯 {slot} 값이 원본 필드와 다름: {value[:40]}",
                        )
                    )
    return problems, used
