"""별표 규정 항목의 이름·CAS 색인. 금지·제한 판정은 성분 마스터를 거치지 않고 이 색인으로 한다.

한 규정 항목은 여러 이름을 가진다(별표 이름, 줄바꿈된 이름, 괄호 안 별명, `(예 : ...)` 예시,
화학물질명, 군 표기를 뗀 어간). 이름마다 **근거 종류(via)**를 기록해
어떤 이름으로 맞았는지를 결과에 남긴다.
CAS는 별표의 "대표 CAS 예시"이며 다른 번호의 화학물질도 해당될 수 있다(별표 유의사항 1).
"""

import json
import re
import sqlite3
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from flipfact.config import DB_PATH, RULE_ALIAS_MIN_KEY_LENGTH
from flipfact.regulation.keys import exact_key, group_stem, variant_key
from flipfact.regulation.name_match import split_examples, strip_trailing_parenthesis

NameVia = Literal["name", "name_base", "name_paren", "example", "chemical_name", "group_stem"]
NameLevel = Literal[
    "exact", "variant"
]  # exact: 기호 차이만, variant: 구명칭·염료 표기까지 맞춰야 일치
_TRAILING_PAREN_CONTENT = re.compile(r"[(\[]([^()\[\]]*)[)\]]\s*$")
# 이름 전체(`name`)와 괄호 앞 이름(`name_base`)은 길이 제한이 없다.
# 나머지 별칭류는 짧으면 쓰지 않는다.
_NO_MIN_LENGTH: frozenset[NameVia] = frozenset({"name", "name_base"})


class RuleRecord(BaseModel):
    """별표 한 항목(`regulation_rules` 행 + 이름·CAS)."""

    id: str
    source_id: str
    law_name: str
    notice_no: str
    effective_date: str
    annex: int
    category: str
    seq: int
    name: str
    name_lines: list[str] = Field(default_factory=list)
    chemical_names: list[str] = Field(default_factory=list)
    cas: list[str] = Field(default_factory=list)
    footnote_marks: list[str] = Field(default_factory=list)
    footnote_texts: list[str] = Field(default_factory=list)  # 각주 표시가 가리키는 별표 각주 원문
    limit_raw: str | None = None
    limit_percent: float | None = None
    note_raw: str | None = None


class NameHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule_id: str
    via: NameVia
    level: NameLevel


def _name_texts(rule: RuleRecord) -> Iterator[tuple[str, NameVia]]:
    """규정 항목 하나가 가진 (이름 문자열, 근거 종류)를 만든다."""
    lines = list(dict.fromkeys([*rule.name_lines, rule.name]))
    for line in lines:
        yield line, "name"
        without_examples, examples = split_examples(line)
        base = strip_trailing_parenthesis(without_examples).strip()
        if base and exact_key(base) != exact_key(line):
            yield base, "name_base"
        paren = _TRAILING_PAREN_CONTENT.search(unicodedata.normalize("NFKC", without_examples))
        if paren and paren.group(1).strip():
            yield paren.group(1), "name_paren"
        for example in examples:
            yield example, "example"
    for chemical in rule.chemical_names:
        yield chemical, "chemical_name"


class RuleIndex:
    def __init__(self, rules: Sequence[RuleRecord]) -> None:
        self.rules: dict[str, RuleRecord] = {rule.id: rule for rule in rules}
        self._by_variant: dict[str, set[tuple[str, NameVia, str]]] = defaultdict(set)
        self._by_cas: dict[str, set[str]] = defaultdict(set)
        for rule in rules:
            self._add_rule(rule)

    def _add_rule(self, rule: RuleRecord) -> None:
        for cas in rule.cas:
            self._by_cas[cas].add(rule.id)
        for text, via in _name_texts(rule):
            self._add_name(rule.id, text, via)
            if via in ("name", "name_base"):
                stem = group_stem(variant_key(text), min_length=RULE_ALIAS_MIN_KEY_LENGTH)
                if stem:
                    self._by_variant[stem].add((rule.id, "group_stem", stem))

    def _add_name(self, rule_id: str, text: str, via: NameVia) -> None:
        key = variant_key(text)
        if not key:
            return
        if via not in _NO_MIN_LENGTH and len(key) < RULE_ALIAS_MIN_KEY_LENGTH:
            return
        self._by_variant[key].add((rule_id, via, exact_key(text)))

    def lookup_name(self, text: str) -> list[NameHit]:
        """토큰 하나와 같은 키를 가진 규정 항목 이름을 모두 돌려준다. (정렬해서 결과가 항상 같다)"""
        token_exact = exact_key(text)
        entries = self._by_variant.get(variant_key(text), ())
        hits = {
            NameHit(
                rule_id=rule_id,
                via=via,
                level="exact" if entry_exact == token_exact or via == "group_stem" else "variant",
            )
            for rule_id, via, entry_exact in entries
        }
        return sorted(hits, key=lambda h: (h.rule_id, h.via, h.level))

    def lookup_group_stem(self, key: str) -> list[str]:
        """`variant_key`로 이미 바꾼 어간과 같은 군 표기 규정 항목(`X 및 그 염류` 등)의 id."""
        return sorted(
            {rule_id for rule_id, via, _ in self._by_variant.get(key, ()) if via == "group_stem"}
        )

    def lookup_cas(self, cas: str) -> list[str]:
        return sorted(self._by_cas.get(cas, ()))


def load_rules(db_path: Path = DB_PATH) -> list[RuleRecord]:
    """SQLite에서 별표 규정 항목을 읽는다. 순서는 id 순이라 항상 같다."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        names = _group(
            conn,
            "select rule_id, name from regulation_rule_names where kind=? order by 1, 2",
            "chemical_name",
        )
        cas = _group(conn, "select rule_id, cas_no from regulation_rule_cas order by 1, 2")
        footnotes = {
            (row["annex"], row["category"]): json.loads(row["footnotes"])
            for row in conn.execute("select annex, category, footnotes from annex_tables")
        }
        rules = []
        for row in conn.execute("select * from regulation_rules order by id"):
            marks = json.loads(row["footnote_marks"])
            table_notes = footnotes.get((row["annex"], row["category"]), {})
            rules.append(
                RuleRecord(
                    id=row["id"],
                    source_id=row["source_id"],
                    law_name=row["law_name"],
                    notice_no=row["notice_no"],
                    effective_date=row["effective_date"],
                    annex=row["annex"],
                    category=row["category"],
                    seq=row["seq"],
                    name=row["name"],
                    name_lines=json.loads(row["name_lines"]),
                    chemical_names=names.get(row["id"], []),
                    cas=cas.get(row["id"], []),
                    footnote_marks=marks,
                    footnote_texts=[table_notes[m] for m in marks if m in table_notes],
                    limit_raw=row["limit_raw"],
                    limit_percent=row["limit_percent"],
                    note_raw=row["note_raw"],
                )
            )
        return rules
    finally:
        conn.close()


def _group(conn: sqlite3.Connection, sql: str, *params: str) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for rule_id, value in conn.execute(sql, params):
        grouped[rule_id].append(value)
    return grouped


def iter_all_names(rules: Iterable[RuleRecord]) -> Iterator[tuple[str, str, NameVia]]:
    """(규정 id, 이름, 근거 종류)를 모두 낸다. 평가 스크립트가 쓴다."""
    for rule in rules:
        for text, via in _name_texts(rule):
            yield rule.id, text, via


def load_master_cas(db_path: Path = DB_PATH) -> dict[str, list[str]]:
    """성분 마스터의 성분 id -> CAS 목록. 정규화 결과로 규정을 찾는 보조 경로가 쓴다."""
    conn = sqlite3.connect(db_path)
    try:
        return dict(_group(conn, "select ingredient_id, cas_no from ingredient_cas order by 1, 2"))
    finally:
        conn.close()


def load_master_names(db_path: Path = DB_PATH) -> dict[str, str]:
    """성분 마스터의 성분 id -> 표준 한글명. 정규화 결과로 별표 이름을 찾는 보조 경로가 쓴다."""
    conn = sqlite3.connect(db_path)
    try:
        return dict(conn.execute("select id, name_ko from ingredients order by id"))
    finally:
        conn.close()


def load_master_synonyms(db_path: Path = DB_PATH) -> dict[str, list[str]]:
    """성분 마스터의 성분 id -> 이명과 영문명(INCI). 별표와 표기가 다른 동의어를 잇는 보조 경로."""
    conn = sqlite3.connect(db_path)
    try:
        synonyms: dict[str, list[str]] = {}
        sql = (
            "select ingredient_id, alias from ingredient_aliases "
            "union select id, name_inci from ingredients where name_inci is not null order by 1, 2"
        )
        for ingredient_id, text in conn.execute(sql):
            synonyms.setdefault(ingredient_id, []).append(text)
        return synonyms
    finally:
        conn.close()
