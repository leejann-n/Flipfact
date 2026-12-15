# ruff: noqa: E501
"""Stage 2: 퍼지 매칭 (rapidfuzz). 정확 일치에 실패한 원문의 오탈자·표기 차이를 잡는다.

정규화 키끼리 문자열 유사도(0~100)를 비교하고, 임계값 이상인 가장 비슷한 마스터 키를 고른다.
점수 방식 후보(dev로 비교, ADR-009):
- `ratio`: 키의 글자(음절) 단위 편집 거리 유사도
- `ratio_jamo`: 한글을 자모로 풀어서(NFD) 비교. 모음 하나가 틀린 오탈자를 "글자 하나 틀림"이 아니라
  "자모 하나 틀림"으로 셈해서 점수가 덜 깎인다.
- `jaro_winkler`, `wratio`: 비교용
`is_uncertain`: 점수가 임계값에 가깝거나(`FUZZY_UNCERTAIN_BAND`), 다른 성분이 비슷한 점수로 따라붙거나
(`FUZZY_MARGIN`), 같은 키에 성분이 여럿이면 true.
"""

import unicodedata
from collections.abc import Callable

from rapidfuzz import fuzz, process
from rapidfuzz.distance import JaroWinkler

from flipfact.config import (
    FUZZY_MARGIN,
    FUZZY_MIN_KEY_LENGTH,
    FUZZY_SCORER,
    FUZZY_THRESHOLD,
    FUZZY_UNCERTAIN_BAND,
)
from flipfact.normalize.keys import normalize_key
from flipfact.normalize.master import MasterTable
from flipfact.normalize.models import MatchResult


def _jamo(key: str) -> str:
    return unicodedata.normalize("NFD", key)


def _jaro(a: str, b: str, *, processor: object = None, score_cutoff: float | None = None) -> float:
    return JaroWinkler.normalized_similarity(a, b) * 100


SCORERS: dict[str, tuple[Callable, Callable[[str], str]]] = {
    "ratio": (fuzz.ratio, str),
    "ratio_jamo": (fuzz.ratio, _jamo),
    "jaro_winkler": (_jaro, str),
    "wratio": (fuzz.WRatio, str),
}


class FuzzyMatcher:
    stage = "fuzzy"

    def __init__(
        self,
        master: MasterTable,
        scorer: str = FUZZY_SCORER,
        threshold: float = FUZZY_THRESHOLD,
    ) -> None:
        if scorer not in SCORERS:
            raise ValueError(f"모르는 점수 방식: {scorer}")
        self.master = master
        self.threshold = threshold
        self.scorer, self.transform = SCORERS[scorer]
        self.keys = list(master.by_key)
        self.choices = [self.transform(k) for k in self.keys]

    def candidates(
        self, raw: str, cutoff: float | None = None, limit: int = 5
    ) -> list[tuple[str, float]]:
        """(마스터 키, 점수) 목록. 점수 내림차순. 튜닝 스크립트도 이 함수를 쓴다."""
        key = normalize_key(raw)
        if len(key) < FUZZY_MIN_KEY_LENGTH:
            return []
        found = process.extract(
            self.transform(key),
            self.choices,
            scorer=self.scorer,
            limit=limit,
            score_cutoff=self.threshold if cutoff is None else cutoff,
        )
        return [(self.keys[index], float(score)) for _choice, score, index in found]

    def match(self, raw: str) -> MatchResult | None:
        found = self.candidates(raw)
        if not found:
            return None
        top_key, top_score = found[0]
        via, ids = self.master.lookup(top_key)  # type: ignore[misc]
        alternatives = list(ids[1:])
        uncertain = len(ids) > 1 or top_score < self.threshold + FUZZY_UNCERTAIN_BAND
        for other_key, other_score in found[1:]:
            _via, other_ids = self.master.lookup(other_key)  # type: ignore[misc]
            if set(other_ids) <= set(ids):
                continue
            if top_score - other_score < FUZZY_MARGIN:
                uncertain = True
                alternatives += [i for i in other_ids if i not in ids and i not in alternatives]
        return MatchResult(
            raw=raw,
            ingredient_id=ids[0],
            stage="fuzzy",
            score=top_score / 100,
            is_uncertain=uncertain,
            alternative_ids=tuple(alternatives),
            matched_via=f"fuzzy_{via}",
        )
