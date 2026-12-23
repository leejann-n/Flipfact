# ruff: noqa: E501  (한국어 설명 줄 길이)
"""알레르기로 표시한 이름이 성분표에 있는지 판정한다 (ADR-044 결정 15).

상태는 네 가지이고 위에서부터 먼저 걸리는 것이 상태다.
- `found`: 글자 비교가 일치하거나(무조건), 입력이 확정 매칭이고 성분표의 확정 매칭 토큰이 같은 성분이다.
- `uncertain`: 비슷한 이름이 있어 확인 안내. 성분표 토큰이 불확실 매칭이면 `found`로 올리지 않는다.
- `unrecognized`: 입력 이름을 성분으로 확인하지 못했다. **"없음"이라고 하지 않는다.**
- `none`: 성분으로 확인된 이름이 성분표에 없다.

정규화기는 바꾸지 않고 주입받아 쓴다(`match`만 부른다). 이 모듈은 외부 호출을 하지 않는다.
"""

import re
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from flipfact.normalize.models import MatchResult

AllergyStatus = Literal["found", "uncertain", "unrecognized", "none"]
Via = Literal["letters", "id"]


def squash(name: str) -> str:
    """대소문자·공백·기호를 무시하고 비교하려고 글자와 숫자만 남긴다."""
    return re.sub(r"[^0-9a-z가-힣]", "", name.casefold())


def allergy_on_label(allergy: str, token_texts: Iterable[str]) -> bool:
    """알레르기 이름이 성분표 토큰과 글자가 같은가(대소문자·공백·기호 무시). 별칭은 못 찾는다."""
    key = squash(allergy)
    return bool(key) and any(squash(text) == key for text in token_texts)


class LabelToken(Protocol):
    text: str
    match: MatchResult


class Matcher(Protocol):
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult: ...


@dataclass(frozen=True)
class AllergyPolicy:
    """dev에서 비교하는 정책 (ADR-044 결정 16). 기본값이 선택 규칙의 마지막 동점 기준이다."""

    input_uncertain: Literal["candidates", "unrecognized"] = "candidates"
    use_alternatives: bool = True  # 불확실 토큰의 대안 후보(alternative_ids)를 후보에 쓴다


class SameIngredient:
    """같은 성분인가: 같은 `ingredient_id`, 같은 CAS(선택), 사람이 판정한 같은 성분 쌍(선택)."""

    def __init__(
        self,
        cas: dict[str, set[str]] | None = None,
        equivalences: Iterable[frozenset[str]] = (),
    ) -> None:
        self._cas = cas or {}
        self._pairs = {frozenset(pair) for pair in equivalences}

    @classmethod
    def from_db(
        cls,
        db_path: Path,
        *,
        use_cas: bool = True,
        equivalences: Iterable[frozenset[str]] = (),
    ) -> "SameIngredient":
        cas: dict[str, set[str]] = {}
        if use_cas:
            conn = sqlite3.connect(db_path)
            for ingredient_id, cas_no in conn.execute(
                "select ingredient_id, cas_no from ingredient_cas"
            ):
                if cas_no:
                    cas.setdefault(ingredient_id, set()).add(cas_no.strip())
            conn.close()
        return cls(cas, equivalences)

    def __call__(self, a: str, b: str) -> bool:
        if a == b or frozenset((a, b)) in self._pairs:
            return True
        return bool(self._cas.get(a, set()) & self._cas.get(b, set()))


def _same_id(a: str, b: str) -> bool:
    return a == b


@dataclass(frozen=True)
class AllergyResult:
    allergy: str
    status: AllergyStatus
    via: Via | None = None  # found일 때: 글자가 같아서(letters) / 성분 id가 같아서(id)
    token_text: str | None = None  # found·uncertain일 때 성분표의 해당 토큰
    unidentified_count: int = 0  # 성분표에서 성분으로 확인하지 못한 토큰 수
    input_match: MatchResult | None = None  # 입력 이름의 정규화 결과(평가·진단용)


def _candidates(match: MatchResult, policy: AllergyPolicy) -> list[str]:
    if match.ingredient_id is None:
        return []
    ids = [match.ingredient_id]
    if policy.use_alternatives:
        ids.extend(match.alternative_ids)
    return ids


def check_allergy(
    allergy: str,
    tokens: Sequence[LabelToken],
    matcher: Matcher,
    *,
    policy: AllergyPolicy = AllergyPolicy(),
    same=_same_id,  # type: ignore[no-untyped-def]
) -> AllergyResult:
    name = allergy.strip()
    if not name:
        raise ValueError("알레르기 이름이 비어 있다")
    unidentified = sum(1 for t in tokens if t.match.ingredient_id is None)

    seen: list[MatchResult] = []

    def result(status: AllergyStatus, **extra: object) -> AllergyResult:
        return AllergyResult(
            name,
            status,
            unidentified_count=unidentified,
            input_match=seen[0] if seen else None,
            **extra,  # type: ignore[arg-type]
        )

    key = squash(name)
    for token in tokens:  # ① 글자 비교(기존 방식)는 무조건 found
        if key and squash(token.text) == key:
            return result("found", via="letters", token_text=token.text)

    match = matcher.match(name)
    seen.append(match)
    if match.ingredient_id is None:  # ② 입력을 성분으로 확인하지 못함
        return result("unrecognized")

    if not match.is_uncertain:  # ③ 확정 입력
        for token in tokens:
            tm = token.match
            if (
                tm.ingredient_id is not None
                and not tm.is_uncertain
                and same(match.ingredient_id, tm.ingredient_id)
            ):
                return result("found", via="id", token_text=token.text)
        for token in tokens:
            tm = token.match
            if tm.is_uncertain and any(
                same(match.ingredient_id, c) for c in _candidates(tm, policy)
            ):
                return result("uncertain", token_text=token.text)
        return result("none")

    if policy.input_uncertain == "unrecognized":  # ④ 불확실 입력
        return result("unrecognized")
    mine = _candidates(match, policy)
    for token in tokens:
        if any(same(a, b) for a in mine for b in _candidates(token.match, policy)):
            return result("uncertain", token_text=token.text)
    return result("unrecognized")


def allergy_message(result: AllergyResult) -> str:
    """사용자에게 보이는 문장(존댓말, ADR-044 결정 17). 코드가 만들며 의학적 판단이 아니다."""
    name = result.allergy
    if result.status == "found":
        if result.via == "letters":
            return f"내가 표시한 '{name}'이(가) 성분표에 있습니다."
        return f"내가 표시한 '{name}'은(는) 성분표의 '{result.token_text}'와(과) 같은 성분입니다."
    if result.status == "uncertain":
        return (
            f"내가 표시한 '{name}'와(과) 같은 성분일 수 있는 '{result.token_text}'이(가) "
            "성분표에 있습니다. 같은 성분인지 확실하지 않으니 성분표를 직접 확인하세요."
        )
    if result.status == "unrecognized":
        return (
            f"'{name}'은(는) 성분으로 확인하지 못했습니다. "
            "이 이름이 성분표에 있는지 판단할 수 없으니 성분표를 직접 확인하세요."
        )
    text = f"내가 표시한 '{name}'은(는) 성분표에서 같은 성분으로 확인되지 않았습니다."
    if result.unidentified_count:
        text += (
            f" 다만 성분표에서 성분으로 확인하지 못한 항목이 {result.unidentified_count}개 "
            "있어 없다는 뜻은 아닙니다."
        )
    return text
