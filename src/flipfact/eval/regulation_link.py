"""별표 규정 항목 <-> 성분 마스터 연결 측정. (U9, Phase 03 규정 검사 설계의 입력)

규정 항목이 마스터의 어느 성분인지 연결하는 방법과 연결률을 잰다.
1. CAS 번호가 같다 (가장 강한 근거)
2. 이름이 같다 (정규화, 표기법, 군 표기, 영문명 단계. `regulation/name_match.py`)

주의: 이 값은 **연결률**이지 연결이 맞는지(정확도)가 아니다. 이름 일치는 같은 이름의 다른 물질을
이을 수 있고, 한 규정 항목이 군(`X 및 그 염류`)이라 마스터의 여러 성분에 대응하기도 한다.
그래서 여러 성분에 연결된 항목 수와, CAS 연결과 이름 연결이 같은 성분을 가리키는지(일관성)도 센다.
"""

import sqlite3
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, Field

from flipfact.eval.regulation_xcheck import UNMATCHED, build_index, first_match

CAS_METHOD = "CAS"
LINK_METHODS = [CAS_METHOD, "EXACT", "VARIANT", "GROUP", "ENGLISH"]
UNLINKED = "UNLINKED"


class MasterRecord(BaseModel):
    id: str
    name_ko: str
    aliases: list[str] = Field(default_factory=list)
    name_inci: str | None = None
    cas: list[str] = Field(default_factory=list)


class RuleRecord(BaseModel):
    id: str
    annex: int
    category: str
    names: list[str]
    cas: list[str] = Field(default_factory=list)


class RuleLink(BaseModel):
    rule_id: str
    method: str  # LINK_METHODS 중 하나 또는 UNLINKED (CAS가 있으면 CAS가 우선)
    master_ids: list[str] = Field(default_factory=list)
    cas_master_ids: list[str] = Field(default_factory=list)  # CAS로 찾은 성분 (참고)
    name_method: str = UNMATCHED
    name_master_ids: list[str] = Field(default_factory=list)  # 이름으로 찾은 성분 (참고)


def link_rules(rules: Sequence[RuleRecord], masters: Sequence[MasterRecord]) -> list[RuleLink]:
    """규정 항목마다 마스터 성분을 찾는다. CAS 연결을 먼저 쓰고, 없으면 이름 연결을 쓴다."""
    by_cas: dict[str, set[str]] = defaultdict(set)
    for master in masters:
        for cas in master.cas:
            by_cas[cas].add(master.id)
    index = build_index(
        [(m.id, [m.name_ko, *m.aliases], [m.name_inci] if m.name_inci else []) for m in masters]
    )
    links = []
    for rule in rules:
        cas_hits = sorted({mid for cas in rule.cas for mid in by_cas.get(cas, ())})
        name = first_match(rule.id, rule.names, [], index)
        if cas_hits:
            method, ids = CAS_METHOD, cas_hits
        elif name.level != UNMATCHED:
            method, ids = name.level, name.counterparts
        else:
            method, ids = UNLINKED, []
        links.append(
            RuleLink(
                rule_id=rule.id,
                method=method,
                master_ids=ids,
                cas_master_ids=cas_hits,
                name_method=name.level,
                name_master_ids=name.counterparts,
            )
        )
    return links


def summarize_links(
    rules: Sequence[RuleRecord], links: Sequence[RuleLink], masters: Sequence[MasterRecord]
) -> dict[str, object]:
    """연결률과 방법별·구분별 건수, 여러 성분에 연결된 항목 수, CAS-이름 일관성."""
    by_rule = {r.id: r for r in rules}
    total = len(links)
    linked = [link for link in links if link.method != UNLINKED]
    groups: dict[str, list[RuleLink]] = defaultdict(list)
    for link in links:
        rule = by_rule[link.rule_id]
        groups[f"별표 {rule.annex} {rule.category}".strip()].append(link)
    both = [link for link in links if link.cas_master_ids and link.name_master_ids]
    agree = [link for link in both if set(link.cas_master_ids) & set(link.name_master_ids)]
    return {
        "마스터 성분 수": len(masters),
        "마스터 중 CAS가 있는 성분 수": sum(1 for m in masters if m.cas),
        "전체": total,
        "연결": len(linked),
        "연결률": len(linked) / total,
        "방법별": {
            m: sum(1 for link in links if link.method == m) for m in [*LINK_METHODS, UNLINKED]
        },
        "구분별 연결률": {
            name: {"전체": len(items), "연결": sum(1 for i in items if i.method != UNLINKED)}
            for name, items in sorted(groups.items())
        },
        "CAS가 있는 항목": sum(1 for r in rules if r.cas),
        "CAS로 연결": sum(1 for link in links if link.cas_master_ids),
        "이름으로 연결": sum(1 for link in links if link.name_master_ids),
        "성분 2개 이상에 연결": sum(1 for link in linked if len(link.master_ids) > 1),
        "CAS와 이름이 모두 연결": len(both),
        "그중 같은 성분을 가리킴": len(agree),
    }


def load_link_inputs(db_path: Path) -> tuple[list[RuleRecord], list[MasterRecord]]:
    """build_db.py가 만든 SQLite에서 연결 입력을 읽는다."""
    with sqlite3.connect(db_path) as conn:
        names: dict[str, list[str]] = defaultdict(list)
        cas: dict[str, list[str]] = defaultdict(list)
        rules = conn.execute(
            "SELECT id, annex, category, name FROM regulation_rules ORDER BY id"
        ).fetchall()
        for rule_id, _annex, _category, name in rules:
            names[rule_id].append(name)
        for rule_id, name in conn.execute("SELECT rule_id, name FROM regulation_rule_names"):
            if name not in names[rule_id]:
                names[rule_id].append(name)
        for rule_id, cas_no in conn.execute("SELECT rule_id, cas_no FROM regulation_rule_cas"):
            cas[rule_id].append(cas_no)
        master_cas: dict[str, list[str]] = defaultdict(list)
        for ingredient_id, cas_no in conn.execute(
            "SELECT ingredient_id, cas_no FROM ingredient_cas"
        ):
            master_cas[ingredient_id].append(cas_no)
        aliases: dict[str, list[str]] = defaultdict(list)
        for ingredient_id, alias in conn.execute(
            "SELECT ingredient_id, alias FROM ingredient_aliases"
        ):
            aliases[ingredient_id].append(alias)
        masters = conn.execute(
            "SELECT id, name_ko, name_inci FROM ingredients ORDER BY id"
        ).fetchall()
    return (
        [RuleRecord(id=i, annex=a, category=c, names=names[i], cas=cas[i]) for i, a, c, _ in rules],
        [
            MasterRecord(id=i, name_ko=n, name_inci=inci, aliases=aliases[i], cas=master_cas[i])
            for i, n, inci in masters
        ],
    )
