# ruff: noqa: E501  (한국어 설명 줄 길이)
"""rules 평가셋 (b) 라벨 만들기. (ADR-014)

후보(API가 한국 금지·제한 항목으로 가리킨 토큰)를 API 항목 묶음으로 나눠 라벨을 정한다.
- 자동 양성(`name_link_auto`): API 항목과 이름이 EXACT·VARIANT 단계로 일치하는 별표 항목이 있고,
  그 항목들이 모두 같은 별표·같은 사용한도·같은 조건이다. **이름 비교로 만든 라벨이라 독립 검증이 아니고
  checker와 같은 종류의 근거라서 recall이 높게 나올 수 있다.**
- 사람이 승인한 판단(`llm_assisted`): AI가 별표 원문(파싱 DB)을 찾아 근거를 달고 사용자가 승인했다.
  `data/manual/rules_product_group_decisions.csv`에 별표 근거(note)와 함께 둔다.
- 후보에 안 걸린 토큰은 `no_candidate`다. 사람이 음성으로 확인한 것이 아니다.
라벨 파일에는 성분 원문을 넣지 않는다(브랜드 원문은 저장소에 두지 않는다).
"""

import csv
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from flipfact.eval.normalize_gold import token_sha8
from flipfact.eval.regulation_xcheck import ApiRecord, build_index, first_match
from flipfact.eval.rules_products import Candidate
from flipfact.normalize.parser import IngredientToken
from flipfact.regulation.index import RuleRecord

Label = Literal["positive", "not_applicable", "ambiguous", "no_candidate"]
ExpectedType = Literal["", "restricted", "prohibited", "prohibited_conditional"]
CHECKED_AUTO = "name_link_auto"
CHECKED_LLM_ASSISTED = "llm_assisted"
AUTO_LEVELS = ("EXACT", "VARIANT")
DECISION_COLUMNS = ("group_key", "decision", "expected_type", "checked", "annex_rule_ids", "note")
LABEL_COLUMNS = [
    "split",
    "product_id",
    "token_index",
    "token_sha8",
    "label",
    "expected_type",
    "checked",
    "group_key",
    "annex_rule_ids",
    "note",
]


class GroupDecision(BaseModel):
    group_key: str
    label: Label
    expected_type: ExpectedType = ""
    checked: str
    annex_rule_ids: list[str] = []
    note: str = ""


def group_key(candidate: Candidate) -> str:
    return " | ".join(candidate.api_names)


def load_group_decisions(path: Path) -> dict[str, GroupDecision]:
    """사람이 승인한 묶음 판단. 근거(note)가 없거나 값이 이상하면 파일 전체를 거부한다."""
    decisions: dict[str, GroupDecision] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in DECISION_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path}: 필수 열이 없다: {missing}")
        for number, row in enumerate(reader, start=2):
            where = f"{path}:{number}"
            if row["decision"] not in ("positive", "not_applicable", "ambiguous"):
                raise ValueError(f"{where}: decision 값이 이상하다: {row['decision']!r}")
            if not row["note"].strip():
                raise ValueError(f"{where}: 별표 근거(note)가 필요하다")
            if row["decision"] == "positive" and not row["expected_type"]:
                raise ValueError(f"{where}: positive에는 expected_type이 필요하다")
            if row["group_key"] in decisions:
                raise ValueError(f"{where}: group_key가 중복이다: {row['group_key']!r}")
            decisions[row["group_key"]] = GroupDecision(
                group_key=row["group_key"],
                label=row["decision"],  # type: ignore[arg-type]
                expected_type=row["expected_type"],  # type: ignore[arg-type]
                checked=row["checked"] or CHECKED_LLM_ASSISTED,
                annex_rule_ids=[r for r in row["annex_rule_ids"].split(";") if r],
                note=row["note"],
            )
    return decisions


def _normalized(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def auto_decisions(
    candidates: Sequence[Candidate],
    apis: Sequence[ApiRecord],
    xcheck_rules: Sequence,  # regulation_xcheck.RuleRecord (이름 목록을 가진 규칙)
    rules: Sequence[RuleRecord],
) -> dict[str, GroupDecision]:
    """자동 양성 조건을 만족하는 묶음만 돌려준다. 만족하지 못한 묶음은 결과에 없다(사람이 본다)."""
    api_by_id = {a.id: a for a in apis}
    rule_by_id = {r.id: r for r in rules}
    index = build_index([(r.id, r.names, []) for r in xcheck_rules])
    api_ids_by_group: dict[str, set[str]] = defaultdict(set)
    for candidate in candidates:
        api_ids_by_group[group_key(candidate)].update(candidate.api_ids)
    approved: dict[str, GroupDecision] = {}
    for key, api_ids in sorted(api_ids_by_group.items()):
        linked: set[str] = set()
        levels_ok = True
        for api_id in sorted(api_ids):
            api = api_by_id[api_id]
            link = first_match(api.id, [api.name_ko], api.names_en, index)
            if link.level not in AUTO_LEVELS:
                levels_ok = False
            linked.update(link.counterparts)
        if not levels_ok or not linked:
            continue
        members = [rule_by_id[r] for r in sorted(linked)]
        signatures = {
            (m.annex, _normalized(m.limit_raw), _normalized(m.note_raw), tuple(m.footnote_marks))
            for m in members
        }
        if len(signatures) != 1:
            continue
        annex = members[0].annex
        approved[key] = GroupDecision(
            group_key=key,
            label="positive",
            expected_type="prohibited" if annex == 1 else "restricted",
            checked=CHECKED_AUTO,
            annex_rule_ids=[m.id for m in members],
            note="API 항목과 이름이 일치하는 별표 항목이 모두 같은 별표·사용한도·조건 (이름 비교, 사람 확인 아님)",
        )
    return approved


def build_label_rows(
    split: str,
    tokens_by_product: Mapping[str, Sequence[IngredientToken]],
    candidates: Sequence[Candidate],
    decisions: Mapping[str, GroupDecision],
) -> list[dict[str, str]]:
    """제품의 모든 토큰에 라벨 행을 만든다. 결정이 없는 후보가 있으면 에러다(조용히 빠뜨리지 않는다)."""
    by_token = {(c.product_id, c.token_index): c for c in candidates}
    undecided = sorted({group_key(c) for c in candidates if group_key(c) not in decisions})
    if undecided:
        raise ValueError(f"결정이 없는 후보 묶음이 있다: {undecided}")
    rows = []
    for product_id in sorted(tokens_by_product):
        for token in tokens_by_product[product_id]:
            candidate = by_token.get((product_id, token.index))
            base = {
                "split": split,
                "product_id": product_id,
                "token_index": str(token.index),
                "token_sha8": token_sha8(token),
            }
            if candidate is None:
                rows.append(
                    {
                        **base,
                        "label": "no_candidate",
                        "expected_type": "",
                        "checked": "",
                        "group_key": "",
                        "annex_rule_ids": "",
                        "note": "후보 미검출 (사람이 음성으로 확인한 것이 아님)",
                    }
                )
                continue
            decision = decisions[group_key(candidate)]
            rows.append(
                {
                    **base,
                    "label": decision.label,
                    "expected_type": decision.expected_type,
                    "checked": decision.checked,
                    "group_key": decision.group_key,
                    "annex_rule_ids": ";".join(decision.annex_rule_ids),
                    "note": decision.note,
                }
            )
    return rows


def write_label_rows(path: Path, rows: Sequence[Mapping[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=LABEL_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
