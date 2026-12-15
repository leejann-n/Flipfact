"""Stage 1: 정규화 키 정확 일치. 표준명 → 별칭 → 영문 INCI 순으로 본다."""

from flipfact.normalize.keys import normalize_key
from flipfact.normalize.master import MasterTable
from flipfact.normalize.models import MatchResult


class ExactMatcher:
    stage = "exact"

    def __init__(self, master: MasterTable) -> None:
        self.master = master

    def match(self, raw: str) -> MatchResult | None:
        """못 찾으면 None. 같은 근거로 성분이 여럿이면 id가 앞선 것을 고르고 불확실로 표시한다."""
        found = self.master.lookup(normalize_key(raw))
        if found is None:
            return None
        via, ids = found
        return MatchResult(
            raw=raw,
            ingredient_id=ids[0],
            stage="exact",
            score=1.0,
            is_uncertain=len(ids) > 1,
            alternative_ids=ids[1:],
            matched_via=via,
        )
