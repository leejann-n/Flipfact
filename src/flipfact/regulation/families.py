"""계열명 표. 원문이 성분 하나가 아니라 **계열**을 가리킬 때(`rose ketones`) 별표 규칙들에 연결한다.

성분 정규화는 후보가 있으면 하나를 고르는 구조라 "계열명"을 인식하지 못한다(Phase 02 test 오답 1건).
규정 검사는 이 표로 계열명을 별표의 여러 규칙에 연결하되, 어느 구성원인지 모르므로
`confirmed`가 아니라 **`possible`**로만 낸다.

표(`data/manual/ingredient_families.csv`)의 모든 행은 별표 규칙의 `source_id`를 가져야 하고,
그 규칙이 실제 별표에 있어야 한다. 하나라도 어긋나면 일부만 쓰지 않고 **에러로 거부**한다.
"""

import csv
import re
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from flipfact.config import FAMILIES_PATH, FAMILY_MIN_SERIES_SIZE
from flipfact.regulation.index import RuleRecord, iter_all_names
from flipfact.regulation.keys import exact_key

REQUIRED_COLUMNS = ("family_alias", "member_rule_id", "source_id", "note")
_ISOMER_PREFIX = re.compile(r"^(시스|트랜스|cis|trans)[-\s]*", re.IGNORECASE)
_TRAILING_NUMBER = re.compile(r"[-\s]*\d+[a-zA-Z]?$")
_SERIES_VIA = {"name", "name_base", "name_paren", "example"}


class FamilyDataError(ValueError):
    """계열 표가 규칙에 어긋난다. 메시지에 파일과 행 번호를 담는다."""


class Family(BaseModel):
    model_config = ConfigDict(frozen=True)

    alias: str
    rule_ids: tuple[str, ...]


class FamilyTable:
    def __init__(self, families: Sequence[Family]) -> None:
        self._by_key = {exact_key(f.alias): f for f in families}
        self.families = tuple(families)

    def lookup(self, text: str) -> Family | None:
        return self._by_key.get(exact_key(text))


def load_families(path: Path = FAMILIES_PATH, *, rules: Sequence[RuleRecord]) -> FamilyTable:
    """계열 표를 읽는다. 열이 모자라거나, 별표에 없는 규칙이거나, source_id가 다르면 거부한다."""
    by_id = {rule.id: rule for rule in rules}
    members: dict[str, list[str]] = defaultdict(list)
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise FamilyDataError(f"{path}: 필수 열이 없다: {missing}")
        for row_number, row in enumerate(reader, start=2):
            where = f"{path}:{row_number}"
            alias = (row["family_alias"] or "").strip()
            rule_id = (row["member_rule_id"] or "").strip()
            if not alias or not rule_id:
                raise FamilyDataError(f"{where}: family_alias와 member_rule_id가 필요하다")
            rule = by_id.get(rule_id)
            if rule is None:
                raise FamilyDataError(f"{where}: 별표에 없는 규칙 id `{rule_id}`")
            if (row["source_id"] or "").strip() != rule.source_id:
                raise FamilyDataError(
                    f"{where}: source_id가 별표와 다르다 "
                    f"(표: {row['source_id']!r}, 별표: {rule.source_id!r})"
                )
            if rule_id in members[alias]:
                raise FamilyDataError(f"{where}: `{alias}`에 `{rule_id}`가 중복이다")
            members[alias].append(rule_id)
    return FamilyTable([Family(alias=a, rule_ids=tuple(ids)) for a, ids in members.items()])


class SeriesCandidate(BaseModel):
    stem: str
    rule_ids: list[str]
    names: list[str]


def _series_stem(text: str) -> str | None:
    """`시스-로즈 케톤-2` -> `로즈케톤`. 끝에 번호가 없으면 None."""
    stripped = _ISOMER_PREFIX.sub("", text.strip())
    if not _TRAILING_NUMBER.search(stripped):
        return None
    stem = exact_key(_TRAILING_NUMBER.sub("", stripped))
    return stem or None


def series_alias(name: str) -> str:
    """`시스-로즈 케톤-2` -> `로즈 케톤`. 계열 표에 넣을 이름(원문의 띄어쓰기를 유지한다)."""
    return _TRAILING_NUMBER.sub("", _ISOMER_PREFIX.sub("", name.strip())).strip()


def find_series_candidates(
    rules: Sequence[RuleRecord], *, min_size: int = FAMILY_MIN_SERIES_SIZE
) -> list[SeriesCandidate]:
    """번호가 붙은 이름이 여럿 모이는 묶음을 찾는다. **후보일 뿐**이고 사람이 보고 표에 넣는다."""
    stems: dict[str, dict[str, str]] = defaultdict(dict)
    for rule_id, text, via in iter_all_names(rules):
        if via not in _SERIES_VIA:
            continue
        stem = _series_stem(text)
        if stem and len(stem) >= 2:
            stems[stem].setdefault(rule_id, text)
    found = [
        SeriesCandidate(
            stem=stem, rule_ids=sorted(by_rule), names=[by_rule[r] for r in sorted(by_rule)]
        )
        for stem, by_rule in stems.items()
        if len(by_rule) >= min_size
    ]
    return sorted(found, key=lambda c: (-len(c.rule_ids), c.stem))
