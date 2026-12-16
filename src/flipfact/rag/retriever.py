"""지식 검색. 성분 id 필터 + 의미 검색의 하이브리드다. (Phase 03 K7)

왜 하이브리드인가: 어느 성분의 문서인지는 정규화 결과로 이미 안다. 그것을 의미 검색에 맡기면 이름이
비슷한 다른 성분(예: 소듐하이드록사이드와 포타슘하이드록사이드)의 문서가 섞여 나올 수 있다.
그래서 먼저 `ingredient_id`로 후보를 좁히고(메타데이터 필터), 그 안에서 질문과 가까운 것을 고른다.
`ingredient_ids`를 주지 않으면 전체에서 의미 검색만 한다(평가에서 하이브리드와 비교하는 기준선).

지식이 없는 성분은 결과에 chunk가 없고 `without_knowledge`에 들어간다. 호출한 쪽은 이를
"공식 근거 없음"으로 답해야 하며(PRD A4), 빈자리를 지어내서 채우지 않는다.
"""

from collections.abc import Mapping, Sequence

from pydantic import BaseModel

from flipfact.clients.embedding import EmbeddingClient
from flipfact.clients.vector_store import Hit, VectorStore
from flipfact.config import RETRIEVAL_TOP_K
from flipfact.rag.chunking import SEPARATOR


class Evidence(BaseModel):
    """검색된 근거 하나. 모든 claim은 출처 URL을 가진다."""

    chunk_id: str
    ingredient_id: str
    section: str
    text: str
    claim_ids: list[str]
    source_urls: list[str]
    score: float


class RetrievalResult(BaseModel):
    evidence: list[Evidence]
    without_knowledge: list[str]  # 필터에 준 성분 중 지식 chunk가 하나도 없는 성분


class Retriever:
    def __init__(
        self,
        embedder: EmbeddingClient,
        store: VectorStore,
        rule_ingredients: Mapping[str, str] | None = None,
    ) -> None:
        self._embedder = embedder
        self._store = store
        # 규칙 id → 그 규칙을 근거로 쓴 지식 성분 id
        self._rule_ingredients = rule_ingredients or {}

    def ingredient_ids_for_rules(self, rule_ids: Sequence[str]) -> list[str]:
        """규칙 id들에 연결된 지식 성분 id. 연결된 지식이 없으면 빈 목록이다."""
        found = (self._rule_ingredients.get(r) for r in rule_ids)
        return list(dict.fromkeys(i for i in found if i))

    def retrieve(
        self,
        query: str,
        *,
        ingredient_ids: Sequence[str] | None = None,
        section: str | None = None,
        k: int = RETRIEVAL_TOP_K,
    ) -> RetrievalResult:
        vector = self._embedder.encode([query], "query")[0]
        if ingredient_ids is None:
            hits = self._store.query(vector, k, _where(None, section))
            return RetrievalResult(evidence=[_evidence(h) for h in hits], without_knowledge=[])
        found: list[Hit] = []
        without: list[str] = []
        for ingredient_id in dict.fromkeys(ingredient_ids):
            hits = self._store.query(vector, k, _where(ingredient_id, section))
            if not hits:
                without.append(ingredient_id)
            found += hits
        found.sort(key=lambda h: (-h.score, h.id))
        return RetrievalResult(
            evidence=[_evidence(h) for h in found[:k]], without_knowledge=without
        )


def _where(ingredient_id: str | None, section: str | None) -> dict[str, str] | None:
    where = {}
    if ingredient_id:
        where["ingredient_id"] = ingredient_id
    if section:
        where["section"] = section
    return where or None


def _evidence(hit: Hit) -> Evidence:
    meta = hit.metadata
    return Evidence(
        chunk_id=hit.id,
        ingredient_id=str(meta["ingredient_id"]),
        section=str(meta["section"]),
        text=hit.document,
        claim_ids=str(meta["claim_ids"]).split(SEPARATOR),
        source_urls=str(meta["source_urls"]).split(SEPARATOR),
        score=hit.score,
    )
