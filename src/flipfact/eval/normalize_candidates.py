# ruff: noqa: E501  (한국어 설명 줄 길이)
"""정답 라벨 후보 생성기. **정규화 매처(`normalize/`)와 코드를 공유하지 않는다.**

후보를 매처로 뽑으면 정답이 매처와 같은 쪽으로 쏠려 정확도가 부풀려진다. 그래서 여기서는
- 키 만들기를 따로 구현하고(매처의 규칙과 일부러 다르게 단순하게),
- 유사 후보는 rapidfuzz가 아니라 글자 2-gram Dice 계수로 직접 계산한다.
후보는 "사람이 확인할 대상"이지 정답이 아니다. `confidence`는 확인 순서를 정하는 용도다.
"""

import re
import sqlite3
import unicodedata
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from flipfact.config import DB_PATH

_KEEP = re.compile(r"[^0-9a-z가-힣]")
_INCI_SPLIT = re.compile(r",(?!\d)|(?<!\d),")  # 숫자 쉼표(1,2-)는 나누지 않는다
TOP_K = 5
FUZZY_MIN_DICE = 0.5
HIGH_DICE = 0.9  # 이 이상이고 2위와 격차가 있으면 확신도 '중간'
MARGIN = 0.05


class Candidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    ingredient_id: str
    name_ko: str
    via: str  # exact_name | exact_alias | exact_inci | fuzzy
    score: float


class Proposal(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidates: tuple[Candidate, ...]
    proposed_id: str | None
    confidence: str  # high | medium | low
    reason: str


def make_key(text: str) -> str:
    """NFKC 정규화 후 소문자, 한글·영숫자만 남긴다. (공백·하이픈·괄호·기호는 모두 버린다)"""
    return _KEEP.sub("", unicodedata.normalize("NFKC", text).lower())


def split_inci(value: str | None) -> list[str]:
    if not value:
        return []
    return [p.strip() for p in re.split(r",(?!\d)", value) if p.strip()]


def bigrams(key: str) -> set[str]:
    return {key[i : i + 2] for i in range(len(key) - 1)} if len(key) > 1 else {key}


class MasterIndex:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        conn = sqlite3.connect(db_path)
        self.names: dict[str, str] = {}
        self.exact: dict[str, list[tuple[str, str]]] = defaultdict(list)  # key -> [(id, via)]
        for ingredient_id, name_ko, name_inci in conn.execute(
            "select id, name_ko, name_inci from ingredients"
        ):
            self.names[ingredient_id] = name_ko
            self._add(name_ko, ingredient_id, "exact_name")
            for inci in split_inci(name_inci):
                self._add(inci, ingredient_id, "exact_inci")
        for ingredient_id, alias in conn.execute(
            "select ingredient_id, alias from ingredient_aliases"
        ):
            self._add(alias, ingredient_id, "exact_alias")
        conn.close()
        self.keys = list(self.exact)
        self.gram_index: dict[str, list[int]] = defaultdict(list)
        self.key_grams: list[set[str]] = []
        for i, key in enumerate(self.keys):
            grams = bigrams(key)
            self.key_grams.append(grams)
            for gram in grams:
                self.gram_index[gram].append(i)

    def _add(self, text: str, ingredient_id: str, via: str) -> None:
        key = make_key(text)
        if key and (ingredient_id, via) not in self.exact[key]:
            self.exact[key].append((ingredient_id, via))

    def exact_candidates(self, key: str) -> list[Candidate]:
        return [
            Candidate(ingredient_id=i, name_ko=self.names[i], via=via, score=1.0)
            for i, via in self.exact.get(key, [])
        ]

    def fuzzy_candidates(self, key: str, limit: int = TOP_K) -> list[Candidate]:
        grams = bigrams(key)
        overlap: dict[int, int] = defaultdict(int)
        for gram in grams:
            for idx in self.gram_index.get(gram, ()):
                overlap[idx] += 1
        scored: list[tuple[float, int]] = []
        for idx, shared in overlap.items():
            dice = 2 * shared / (len(grams) + len(self.key_grams[idx]))
            if dice >= FUZZY_MIN_DICE:
                scored.append((dice, idx))
        scored.sort(key=lambda t: (-t[0], self.keys[t[1]]))
        results: list[Candidate] = []
        seen: set[str] = set()
        for dice, idx in scored:
            for ingredient_id, _via in self.exact[self.keys[idx]]:
                if ingredient_id not in seen:
                    seen.add(ingredient_id)
                    results.append(
                        Candidate(
                            ingredient_id=ingredient_id,
                            name_ko=self.names[ingredient_id],
                            via="fuzzy",
                            score=round(dice, 3),
                        )
                    )
            if len(results) >= limit:
                break
        return results[:limit]

    def propose(self, texts: list[str]) -> Proposal:
        """`texts`: 토큰 전체 이름 다음에 `/` 대안들. 먼저 전체 이름으로, 안 맞으면 대안으로 찾는다."""
        for text in texts:
            exact = self.exact_candidates(make_key(text))
            if exact:
                ids = {c.ingredient_id for c in exact}
                if len(ids) == 1:
                    return Proposal(
                        candidates=tuple(exact),
                        proposed_id=exact[0].ingredient_id,
                        confidence="high",
                        reason=f"{exact[0].via} 일치, 마스터에서 유일",
                    )
                return Proposal(
                    candidates=tuple(exact[:TOP_K]),
                    proposed_id=None,
                    confidence="low",
                    reason=f"정확히 맞는 마스터 항목이 {len(ids)}개라 하나를 고를 수 없다",
                )
        key = make_key(texts[0])
        fuzzy = self.fuzzy_candidates(key)
        if not fuzzy:
            return Proposal(candidates=(), proposed_id=None, confidence="low", reason="후보 없음")
        top = fuzzy[0]
        second = fuzzy[1].score if len(fuzzy) > 1 else 0.0
        if top.score >= HIGH_DICE and top.score - second >= MARGIN:
            return Proposal(
                candidates=tuple(fuzzy),
                proposed_id=top.ingredient_id,
                confidence="medium",
                reason=f"유사도 {top.score}로 가장 가깝다 (2위 {second})",
            )
        return Proposal(
            candidates=tuple(fuzzy),
            proposed_id=None,
            confidence="low",
            reason=f"가장 가까운 유사도 {top.score}로 확신이 낮다",
        )
