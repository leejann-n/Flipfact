"""지식 문서 초안을 **이미 받아 둔 공식 자료**에서 만든다. (Phase 03 K3, ADR-013)

출처는 식약처 원료성분정보 API 응답과 고시(별표)다. 문장은 공식 자료의 필드 값을 정해진 틀에 끼워
만든다. LLM이 기억으로 쓰지 않으므로 출처에 없는 말이 생기지 않고, 다시 실행하면 같은 결과다.
- definition: API 기원·정의가 구체적일 때만(`다음의 구조를 갖는`뿐인 일반 문구는 쓰지 않는다)
- regulation: 이름이 닿는 별표 항목의 존재와 사용한도
- caution: 별표 항목의 단서와 각주, 조건부 금지 항목의 조건
- function·skin_fit: 공식 출처가 없어 **비워 둔다** (ADR-013)
`evidence_locator` 끝의 `[rule:<id>]`, `[ingredient:<id>.origin_definition]` 표시를 K4가 읽는다.
"""

import re
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any

from flipfact.config import (
    KNOWLEDGE_API_TITLE,
    KNOWLEDGE_API_URL,
    KNOWLEDGE_NOTICE_URL,
)
from flipfact.rag.select_ingredients import has_specific_definition
from flipfact.regulation.conditions import prohibition_condition
from flipfact.regulation.index import RuleRecord

ANNEX_LABEL = {1: "별표 1(사용할 수 없는 원료)", 2: "별표 2(사용상의 제한이 필요한 원료)"}


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _claim(text: str, url: str, title: str, accessed: date, locator: str) -> dict[str, Any]:
    return {
        "text": _clean(text),
        "source_url": url,
        "source_title": title,
        "accessed": accessed.isoformat(),
        "evidence_locator": locator,
    }


def rule_title(rule: RuleRecord) -> str:
    return f"{rule.law_name} ({rule.notice_no}, 시행 {rule.effective_date})"


def rule_claims(rule: RuleRecord, accessed: date) -> dict[str, list[dict[str, Any]]]:
    """별표 항목 하나에서 regulation·caution claim을 만든다."""
    where = f"고시 {ANNEX_LABEL[rule.annex].split('(')[0]} {rule.category} #{rule.seq}".replace(
        "  ", " "
    )
    locator = f"{where} [rule:{rule.id}]"
    name = _clean(rule.name)
    out: dict[str, list[dict[str, Any]]] = {"regulation": [], "caution": []}

    def make(text: str) -> dict[str, Any]:
        return _claim(text, KNOWLEDGE_NOTICE_URL, rule_title(rule), accessed, locator)

    if rule.annex == 1:
        out["regulation"].append(
            make(f"「{rule.law_name}」 {ANNEX_LABEL[1]}에 '{name}' 항목이 있다.")
        )
        condition = prohibition_condition(rule)
        if condition:
            out["caution"].append(
                make(f"별표 1 '{name}' 항목에는 조건 또는 예외가 붙어 있다: {condition}")
            )
        return out
    limit = _clean(rule.limit_raw) if rule.limit_raw else None
    if limit:
        text = (
            f"「{rule.law_name}」 {ANNEX_LABEL[2]} '{name}' 항목은 사용한도를 '{limit}'로 정한다."
        )
    else:
        text = f"「{rule.law_name}」 {ANNEX_LABEL[2]}에 '{name}' 항목이 있다."
    out["regulation"].append(make(text))
    if rule.note_raw:
        out["caution"].append(make(f"별표 2 '{name}' 항목의 단서: {_clean(rule.note_raw)}"))
    out["caution"] += [
        make(f"별표 2 '{name}' 항목의 각주: {_clean(note)}") for note in rule.footnote_texts
    ]
    return out


def draft_document(
    ingredient_id: str,
    name_ko: str,
    definition: str | None,
    rules: Iterable[RuleRecord],
    api_accessed: date,
    rule_accessed: date,
) -> dict[str, Any]:
    """성분 하나의 문서(YAML로 쓸 사전)를 만든다. 순서는 항상 같다."""
    sections: dict[str, list[dict[str, Any]] | None] = {
        "definition": [],
        "regulation": [],
        "caution": [],
        "function": None,  # 공식 출처 없음 -> 비움
        "skin_fit": None,  # 공식 출처 없음 -> 비움
    }
    if has_specific_definition(definition):
        sections["definition"].append(  # type: ignore[union-attr]
            _claim(
                f"식약처 원료성분정보는 {name_ko}의 기원·정의를 다음과 같이 적는다: "
                f"{_clean(definition or '')}",
                KNOWLEDGE_API_URL,
                KNOWLEDGE_API_TITLE,
                api_accessed,
                f"원료성분정보 API, 원료명 {name_ko}, 기원 및 정의 항목 "
                f"[ingredient:{ingredient_id}.origin_definition]",
            )
        )
    for rule in sorted(rules, key=lambda r: r.id):
        for section, claims in rule_claims(rule, rule_accessed).items():
            sections[section].extend(claims)  # type: ignore[union-attr]
    return {
        "ingredient_id": ingredient_id,
        "name_ko": name_ko,
        "sections": {k: (v or None) for k, v in sections.items()},
    }


def select_rules(rule_ids: Sequence[str], all_rules: dict[str, RuleRecord]) -> list[RuleRecord]:
    return [all_rules[r] for r in rule_ids]
