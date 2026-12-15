# ruff: noqa: E501  (한국어 설명 줄 길이)
"""test 라벨을 **사람 대신 규칙으로** 확인하는 결정적 규칙 엔진 (LLM 판단 없음).

규칙은 `docs/EVAL_PLAN.md`의 라벨 규칙표를 그대로 코드로 옮긴 것이다. 정규식과 사전 조회만 쓴다.
- R1 색상·처방 표기 `[숫자 색상명]`이 붙음 → parse_error
- R2 pH·제품 코드·각주·제N제 표기·함유 문구·`A : B` 설명·괄호 설명이 붙음 → parse_error
- R3 같은 성분의 CI 번호·영문 INCI가 괄호로 붙음 → 그 성분
- R4 정규화 키가 마스터 표준명(`name_ko`)과 완전히 같음 → 그 성분 (동의어·INCI로만 같은 항목은 보지 않는다)
- R5 정규화 키가 마스터 영문 INCI와 완전히 같고, 그 INCI가 마스터 성분 하나에만 연결됨 → 그 성분
  (INCI가 여러 성분에 걸리면 기권. R4·R5는 자동 라벨러와 같은 논리라 독립 검증이 아니다)

엔진은 세 가지 중 하나를 돌려준다.
- decided: 규칙이 하나 이상 맞았고 결과가 모두 같다.
- conflict: 규칙이 둘 이상 맞았는데 결과가 서로 다르다. (사람이 본다)
- abstain: 맞는 규칙이 없다. (사람이 본다. not_in_master·ambiguous·not_an_ingredient는 규칙으로 정하지 않는다)

정답 후보 생성기와 마찬가지로 `flipfact.normalize`나 rapidfuzz, LLM 클라이언트를 가져오지 않는다.
"""

import re
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, ConfigDict

from flipfact.eval.normalize_candidates import MasterIndex, make_key
from flipfact.eval.normalize_gold import INGREDIENT, PARSE_ERROR

COLOR_MARK = re.compile(r"\[\s*\d+\s+[^\]]+\]")
PRODUCT_CODE = re.compile(r"\[[A-Za-z]{1,10}[-_ ]?\d{3,}\]")
PH_NOTE = re.compile(r"\bpH\s*[:：]?\s*\d", re.IGNORECASE)
STAR_FOOTNOTE = re.compile(r"\S\s*[*＊]\s*[가-힣A-Za-z]")
SET_LABEL = re.compile(r"제\s*\d\s*제\s*[:：]")
CONTENT_NOTE = re.compile(r"함유")
COLON_NOTE = re.compile(r"\D\s*[:：]\s*\S")
PAREN_NOTE = re.compile(r"\([^()]*[가-힣A-Za-z][^()]*\d+(?:\.\d+)?\s*%\s*\)")
TRAILING_PAREN = re.compile(r"^(?P<base>.+?)\s*\((?P<inner>[^()]+)\)\s*$")

PARSE_ERROR_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("R1_color_mark", COLOR_MARK),
    ("R2_product_code", PRODUCT_CODE),
    ("R2_ph_note", PH_NOTE),
    ("R2_star_footnote", STAR_FOOTNOTE),
    ("R2_set_label", SET_LABEL),
    ("R2_content_note", CONTENT_NOTE),
    ("R2_colon_note", COLON_NOTE),
    ("R2_paren_note", PAREN_NOTE),
)


class RuleHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule: str
    kind: str
    ingredient_ids: tuple[str, ...] = ()


class RuleOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["decided", "conflict", "abstain"]
    kind: str = ""
    ingredient_ids: tuple[str, ...] = ()
    hits: tuple[RuleHit, ...] = ()


class NameKeyTable:
    """표준명 키 → 마스터 id. 키가 겹치는 표준명은 하나로 정할 수 없어 따로 표시한다."""

    def __init__(self, index: MasterIndex) -> None:
        by_key: dict[str, set[str]] = defaultdict(set)
        for ingredient_id, name_ko in index.names.items():
            by_key[make_key(name_ko)].add(ingredient_id)
        self.unique = {k: next(iter(v)) for k, v in by_key.items() if len(v) == 1}
        self.index = index
        inci_ids: dict[str, set[str]] = defaultdict(set)
        for key, entries in index.exact.items():
            inci_ids[key] = {i for i, via in entries if via == "exact_inci"}
        self.inci_unique = {k: next(iter(v)) for k, v in inci_ids.items() if len(v) == 1}

    def is_inci_of(self, text: str, ingredient_id: str) -> bool:
        return (ingredient_id, "exact_inci") in self.index.exact.get(make_key(text), [])


def _parse_error_hits(text: str) -> list[RuleHit]:
    return [
        RuleHit(rule=name, kind=PARSE_ERROR)
        for name, pattern in PARSE_ERROR_RULES
        if pattern.search(text)
    ]


def _same_ingredient_in_parens(text: str, table: NameKeyTable) -> list[RuleHit]:
    found = TRAILING_PAREN.match(text.strip())
    if not found:
        return []
    ingredient_id = table.unique.get(make_key(found["base"]))
    if ingredient_id and table.is_inci_of(found["inner"], ingredient_id):
        return [
            RuleHit(
                rule="R3_same_ingredient_in_parens",
                kind=INGREDIENT,
                ingredient_ids=(ingredient_id,),
            )
        ]
    return []


def _name_key_equal(text: str, table: NameKeyTable) -> list[RuleHit]:
    ingredient_id = table.unique.get(make_key(text))
    if ingredient_id:
        return [RuleHit(rule="R4_name_key_equal", kind=INGREDIENT, ingredient_ids=(ingredient_id,))]
    return []


def _inci_key_equal(text: str, table: NameKeyTable) -> list[RuleHit]:
    ingredient_id = table.inci_unique.get(make_key(text))
    if ingredient_id:
        return [RuleHit(rule="R5_inci_key_equal", kind=INGREDIENT, ingredient_ids=(ingredient_id,))]
    return []


def apply_rules(text: str, table: NameKeyTable) -> RuleOutcome:
    hits = tuple(
        _parse_error_hits(text)
        + _same_ingredient_in_parens(text, table)
        + _name_key_equal(text, table)
        + _inci_key_equal(text, table)
    )
    if not hits:
        return RuleOutcome(status="abstain")
    results = {(h.kind, h.ingredient_ids) for h in hits}
    if len(results) > 1:
        return RuleOutcome(status="conflict", hits=hits)
    kind, ids = next(iter(results))
    return RuleOutcome(status="decided", kind=kind, ingredient_ids=ids, hits=hits)
