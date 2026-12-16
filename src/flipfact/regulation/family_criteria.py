"""계열 후보를 승인하는 결정적 기준. (ADR-016)

사람이 묶음마다 답하는 대신 기준으로 처리한다. 기준은 다음과 같다.
- **승인**: 묶음 안의 모든 규칙이 같은 별표, 같은 사용한도, 같은 조건(비고·각주)이다.
- **거부**: 하나라도 다르다. (이 기준에서 정해진 단 하나의 거부 사유다.)
- **판단불가**: 기준만으로 정할 수 없다. 사람이 본다.
  - 어간이 너무 짧아 계열명으로 쓸 수 없다(`CI`).
  - 같은 어간을 이름에 가진 다른 규칙이 묶음 밖에 있어 구성원이 완전한지 알 수 없다. 계열명은
    "그 계열의 모든 규칙"을 가리키므로, 일부만 묶으면 나머지를 놓친다. (이 보조 조건은 사용자 기준에
    덧붙인 것이라 ADR-016에 따로 적었다.)
기준은 사용한도·조건의 **문자열이 같은지**만 본다. 같은 뜻이어도 표기가 다르면 거부된다.
"""

import csv
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from flipfact.config import FAMILY_USER_DECISIONS_PATH, RULE_ALIAS_MIN_KEY_LENGTH
from flipfact.regulation.families import SeriesCandidate, series_alias
from flipfact.regulation.index import RuleRecord, iter_all_names
from flipfact.regulation.keys import exact_key

Decision = Literal["approved", "rejected", "undecidable"]


class FamilyVerdict(BaseModel):
    stem: str
    alias: str  # 승인되면 계열 표에 넣을 이름
    decision: Decision
    rule_ids: list[str]
    reasons: list[str]


def _normalized(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _signature(rule: RuleRecord) -> dict[str, object]:
    return {
        "별표": rule.annex,
        "사용한도": _normalized(rule.limit_raw),
        "조건": _normalized(rule.note_raw),
        "각주": tuple(rule.footnote_marks),
    }


def _differences(members: Sequence[RuleRecord]) -> list[str]:
    signatures = [_signature(rule) for rule in members]
    return [
        f"{field}: 서로 다름"
        for field in signatures[0]
        if len({repr(sig[field]) for sig in signatures}) > 1
    ]


def _outside_members_with_stem(
    stem: str, members: Sequence[RuleRecord], all_rules: Sequence[RuleRecord]
) -> list[str]:
    member_ids = {rule.id for rule in members}
    found = {
        rule_id
        for rule_id, text, _via in iter_all_names(all_rules)
        if rule_id not in member_ids and stem in exact_key(text)
    }
    return sorted(found)


def judge_candidate(candidate: SeriesCandidate, all_rules: Sequence[RuleRecord]) -> FamilyVerdict:
    by_id = {rule.id: rule for rule in all_rules}
    members = [by_id[rule_id] for rule_id in candidate.rule_ids]
    alias = series_alias(candidate.names[0])

    def verdict(decision: Decision, reasons: list[str]) -> FamilyVerdict:
        return FamilyVerdict(
            stem=candidate.stem,
            alias=alias,
            decision=decision,
            rule_ids=candidate.rule_ids,
            reasons=reasons,
        )

    differences = _differences(members)
    if differences:
        return verdict("rejected", differences)
    if len(candidate.stem) < RULE_ALIAS_MIN_KEY_LENGTH:
        return verdict(
            "undecidable", [f"어간 `{candidate.stem}`이 너무 짧아 계열명으로 쓸 수 없다"]
        )
    outside = _outside_members_with_stem(candidate.stem, members, all_rules)
    if outside:
        return verdict(
            "undecidable",
            [f"같은 어간을 이름에 가진 규칙이 묶음 밖에 {len(outside)}개 있다: {outside[:5]}"],
        )
    return verdict("approved", ["같은 별표·사용한도·조건"])


USER_DECISION_COLUMNS = ("stem", "decision", "decided_by", "decided_on", "reason")


def load_user_decisions(path: Path = FAMILY_USER_DECISIONS_PATH) -> dict[str, str]:
    """판단불가였던 후보에 사람이 내린 결정(어간 -> approved/rejected). 열이 모자라면 거부한다."""
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in USER_DECISION_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path}: 필수 열이 없다: {missing}")
        decisions: dict[str, str] = {}
        for number, row in enumerate(reader, start=2):
            if row["decision"] not in ("approved", "rejected"):
                raise ValueError(f"{path}:{number}: decision은 approved/rejected여야 한다")
            if not row["reason"].strip():
                raise ValueError(f"{path}:{number}: 사람 결정에는 이유가 필요하다")
            decisions[row["stem"]] = row["decision"]
    return decisions


def apply_user_decision(verdict: FamilyVerdict, decisions: Mapping[str, str]) -> FamilyVerdict:
    """판단불가(undecidable) 후보에만 사람 결정을 적용한다. 기준이 정한 결정은 그대로 둔다."""
    decided = decisions.get(verdict.stem)
    if verdict.decision != "undecidable" or decided is None:
        return verdict
    return verdict.model_copy(
        update={"decision": decided, "reasons": [*verdict.reasons, f"사람 결정: {decided}"]}
    )
