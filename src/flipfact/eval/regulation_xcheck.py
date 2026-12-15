"""별표(주 데이터)와 규제정보 API(독립된 두 번째 출처)의 양방향 교차 대조. (U8, ADR-006)

- 별표 -> API: 별표 항목마다 이름이 같은 API 항목이 있는가. 있으면 그 API 항목에 한국 금지·제한
  표시가 있는가.
- API -> 별표: API의 한국 금지·제한 항목마다 이름이 같은 별표 항목이 있는가.

이름은 느슨한 단계(`MatchLevel`)로 비교하고, **처음 일치한 단계**를 기록한다.
API는 정답이 아니라 두 번째 출처일 뿐이므로, 어긋나는 쪽이 어느 출처의 문제인지는 자동으로
판정하지 않고 원인 분류는 별도로 한다. 이 대조는 보고 전용이며 규정 검사에 쓰지 않는다.
"""

import json
import random
import sqlite3
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, Field

from flipfact.eval.metrics import wilson_interval
from flipfact.regulation.name_match import MatchLevel, english_key, name_keys, variant_key

ENGLISH = "ENGLISH"  # 영문명 일치 (한글 단계에서 못 찾았을 때만)
LEVEL_ORDER = [level.name for level in MatchLevel] + [ENGLISH]
UNMATCHED = "UNMATCHED"


class RuleRecord(BaseModel):
    id: str
    annex: int
    category: str
    names: list[str]  # 파싱된 이름, 이름 줄, 화학물질명


class ApiRecord(BaseModel):
    id: str
    name_ko: str
    names_en: list[str] = Field(default_factory=list)
    korea_prohibited: bool = False
    korea_limited: bool = False

    @property
    def korea(self) -> bool:
        return self.korea_prohibited or self.korea_limited


class Link(BaseModel):
    """한 항목이 상대 출처와 처음 일치한 결과."""

    id: str
    level: str  # LEVEL_ORDER 중 하나 또는 UNMATCHED
    counterparts: list[str] = Field(default_factory=list)


class Direction(BaseModel):
    links: list[Link]

    def counts(self) -> dict[str, int]:
        counted = {name: 0 for name in [*LEVEL_ORDER, UNMATCHED]}
        for link in self.links:
            counted[link.level] += 1
        return counted

    def matched(self) -> int:
        return sum(1 for link in self.links if link.level != UNMATCHED)

    def rate(self) -> float:
        return self.matched() / len(self.links)

    def unmatched_ids(self) -> list[str]:
        return [link.id for link in self.links if link.level == UNMATCHED]


class XcheckResult(BaseModel):
    rule_to_api: Direction  # 별표 -> API (API 전체에서 찾는다)
    rule_to_api_korea: Direction  # 별표 -> API (한국 금지·제한 표시가 있는 항목에서만 찾는다)
    api_korea_to_rule: Direction  # API(한국 금지·제한) -> 별표


def _index(
    records: Sequence[tuple[str, Sequence[str], Sequence[str]]],
) -> dict[str, dict[str, set[str]]]:
    """단계별 역색인: 단계 이름 -> 키 -> 항목 id 집합. records는 (id, 한글이름들, 영문이름들)."""
    index: dict[str, dict[str, set[str]]] = {name: defaultdict(set) for name in LEVEL_ORDER}
    for item_id, names, english in records:
        for level in MatchLevel:
            for name in names:
                for key in name_keys(name, level):
                    index[level.name][key].add(item_id)
        for name in [*names, *english]:
            en_key = english_key(name)
            if en_key:
                index[ENGLISH][en_key].add(item_id)
    return index


def _first_match(
    item_id: str,
    names: Sequence[str],
    english: Sequence[str],
    index: dict[str, dict[str, set[str]]],
) -> Link:
    for level in MatchLevel:
        found = {
            other
            for name in names
            for key in name_keys(name, level)
            for other in index[level.name].get(key, ())
        }
        if found:
            return Link(id=item_id, level=level.name, counterparts=sorted(found))
    found = {
        other
        for name in [*names, *english]
        if (en_key := english_key(name))
        for other in index[ENGLISH].get(en_key, ())
    }
    if found:
        return Link(id=item_id, level=ENGLISH, counterparts=sorted(found))
    return Link(id=item_id, level=UNMATCHED)


def cross_check(rules: Sequence[RuleRecord], apis: Sequence[ApiRecord]) -> XcheckResult:
    korea_apis = [a for a in apis if a.korea]
    index_rules = _index([(r.id, r.names, []) for r in rules])
    index_api_all = _index([(a.id, [a.name_ko], a.names_en) for a in apis])
    index_api_korea = _index([(a.id, [a.name_ko], a.names_en) for a in korea_apis])
    return XcheckResult(
        rule_to_api=Direction(
            links=[_first_match(r.id, r.names, [], index_api_all) for r in rules]
        ),
        rule_to_api_korea=Direction(
            links=[_first_match(r.id, r.names, [], index_api_korea) for r in rules]
        ),
        api_korea_to_rule=Direction(
            links=[_first_match(a.id, [a.name_ko], a.names_en, index_rules) for a in korea_apis]
        ),
    )


def load_inputs(db_path: Path) -> tuple[list[RuleRecord], list[ApiRecord]]:
    """build_db.py가 만든 SQLite에서 대조 입력을 읽는다."""
    with sqlite3.connect(db_path) as conn:
        names: dict[str, list[str]] = defaultdict(list)
        rules = conn.execute(
            "SELECT id, annex, category, name FROM regulation_rules ORDER BY id"
        ).fetchall()
        for rule_id, _annex, _category, name in rules:
            names[rule_id].append(name)
        for rule_id, name in conn.execute("SELECT rule_id, name FROM regulation_rule_names"):
            if name not in names[rule_id]:
                names[rule_id].append(name)
        apis = conn.execute(
            "SELECT id, name_ko, names_en, korea_prohibited, korea_limited "
            "FROM regulation_api_entries ORDER BY id"
        ).fetchall()
    return (
        [RuleRecord(id=i, annex=a, category=c, names=names[i]) for i, a, c, _ in rules],
        [
            ApiRecord(
                id=i,
                name_ko=n,
                names_en=json.loads(en),
                korea_prohibited=bool(kp),
                korea_limited=bool(kl),
            )
            for i, n, en, kp, kl in apis
        ],
    )


def classification_agreement(
    rules: Sequence[RuleRecord], apis: Sequence[ApiRecord], result: XcheckResult
) -> dict[str, int]:
    """별표 1(금지)/별표 2(제한)와 일치한 API 항목의 금지·제한 표시가 같은 방향인지 센다.

    한 별표 항목이 여러 API 항목과 일치하면 하나라도 같은 방향이면 "일치"로 본다.
    """
    by_id = {a.id: a for a in apis}
    kind = {r.id: r.annex for r in rules}
    counted = {"일치": 0, "반대 방향만": 0, "API에 한국 표시 없음": 0}
    for link in result.rule_to_api.links:
        if link.level == UNMATCHED:
            continue
        matched = [by_id[c] for c in link.counterparts]
        want_prohibited = kind[link.id] == 1
        same = any(a.korea_prohibited if want_prohibited else a.korea_limited for a in matched)
        if same:
            counted["일치"] += 1
        elif any(a.korea for a in matched):
            counted["반대 방향만"] += 1
        else:
            counted["API에 한국 표시 없음"] += 1
    return counted


def draw_residual_sample(ids: Sequence[str], size: int, seed: int, label: str) -> list[str]:
    """어긋난 항목에서 원인 분류용 표본을 뽑는다. 방향(label)마다 따로 시드를 만든다."""
    if size > len(ids):
        raise ValueError(f"{label}: 표본 크기({size})가 모집단({len(ids)})보다 크다")
    return sorted(random.Random(f"{seed}:{label}").sample(sorted(ids), size))


MIN_CONTAINMENT_LENGTH = 4  # 이보다 짧은 키는 포함 관계가 우연히 생기기 쉽다


def containment_candidates(name: str, pool: Sequence[tuple[str, str]], limit: int = 3) -> list[str]:
    """이름의 키가 상대 출처 이름 키 안에 들어 있거나, 상대 이름의 키가 이 이름 안에 들어 있는 후보.

    병기 이름이 괄호 안에 있는 경우(예: `X(Y) 및 그 염류`의 Y)처럼 전체 이름의 유사도로는
    찾기 어려운 같은 물질을 원인 분류 때 놓치지 않게 보여주는 참고 정보다.
    일치 판정에는 쓰지 않는다.
    """
    key = variant_key(name)
    if len(key) < MIN_CONTAINMENT_LENGTH:
        return []
    found: list[str] = []
    for _item_id, other in pool:
        other_key = variant_key(other)
        if len(other_key) < MIN_CONTAINMENT_LENGTH:
            continue
        if key in other_key or other_key in key:
            found.append(other)
            if len(found) == limit:
                break
    return found


CAUSE_SPELLING = "표기 차이"
CAUSE_GROUP = "군 표기"
CAUSE_ABSENT = "상대 출처에 없음"
CAUSES = (
    CAUSE_SPELLING,
    CAUSE_GROUP,
    CAUSE_ABSENT,
    "원문 오기",
    "파싱 오류",
    "기준일 차이",
    "기타",
)
CORRESPONDING = (CAUSE_SPELLING, CAUSE_GROUP)  # 상대 출처에 대응하는 항목이 있는 원인


class AdjustedRate(BaseModel):
    """자동 일치율 + 어긋난 항목 중 "실제로는 대응 항목이 있는" 몫을 표본으로 추정해 더한 값."""

    automatic: float
    adjusted: float
    adjusted_low: float  # 표본 비율의 Wilson 95% 하한을 쓴 값
    adjusted_high: float
    corresponding_share: float
    corresponding_share_ci: tuple[float, float]


def adjusted_rate(total: int, matched: int, causes: Sequence[str]) -> AdjustedRate:
    """`causes`는 어긋난 항목에서 뽑은 표본의 원인 목록이다.

    조정 일치율 = (자동 일치 + 어긋난 항목 수 x 표본에서 대응 항목이 있다고 분류된 비율) / 전체.
    표본의 원인은 LLM이 후보 이름을 보고 분류한 것이라 사람 검증이 아니다.
    """
    unmatched = total - matched
    corresponding = sum(1 for c in causes if c in CORRESPONDING)
    share = corresponding / len(causes)
    low, high = wilson_interval(corresponding, len(causes))
    return AdjustedRate(
        automatic=matched / total,
        adjusted=(matched + unmatched * share) / total,
        adjusted_low=(matched + unmatched * low) / total,
        adjusted_high=(matched + unmatched * high) / total,
        corresponding_share=share,
        corresponding_share_ci=(low, high),
    )
