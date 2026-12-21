# ruff: noqa: E501  (한국어 설명 줄 길이)
"""Stage 3: 임베딩 유사도 검색. exact·fuzzy가 못 맞힌 원문만 본다. (생성형 LLM은 쓰지 않는다)

마스터의 모든 키(표준명, 별칭, 영문 INCI)를 임베딩해 색인하고, 원문 임베딩과 코사인 유사도가
가장 높은 키의 성분을 고른다. 글자는 달라도 의미·구성이 비슷한 이름(단어 순서가 바뀐 INCI 등)을
잡는 것이 목적이다. 유사도가 임계값 미만이면 매칭하지 않는다.
`is_uncertain`: 점수가 임계값에 가깝거나, 다른 성분이 비슷한 점수로 따라붙거나, 같은 키에 성분이 여럿일 때.

색인 벡터는 모델·마스터 내용 해시별로 `EMBEDDING_CACHE_DIR`에 캐시한다. (gitignore)
"""

import hashlib
from pathlib import Path

import numpy as np

from flipfact.clients.embedding import EmbeddingClient
from flipfact.config import (
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_CACHE_DIR,
    EMBEDDING_MARGIN,
    EMBEDDING_THRESHOLD,
    EMBEDDING_UNCERTAIN_BAND,
)
from flipfact.normalize.keys import normalize_key
from flipfact.normalize.master import MasterTable
from flipfact.normalize.models import MatchResult


def _master_hash(keys: list[str]) -> str:
    return hashlib.sha256("\n".join(keys).encode("utf-8")).hexdigest()[:12]


def cache_file_name(model_name: str, keys: list[str]) -> str:
    """색인 행렬 캐시 파일 이름. 빌더(배포 번들)와 런타임이 같은 규칙을 쓴다."""
    return f"{model_name}_{_master_hash(keys)}.npy"


def build_index(
    master: MasterTable, client: EmbeddingClient, cache_dir: Path | None = EMBEDDING_CACHE_DIR
) -> tuple[list[str], np.ndarray]:
    """(키 목록, 정규화된 벡터 행렬). 캐시가 있으면 읽는다."""
    keys = list(master.by_key)
    cache = None
    if cache_dir is not None:
        cache = cache_dir / cache_file_name(client.model_name, keys)
        if cache.exists():
            return keys, np.load(cache)
    texts = [master.key_text[k] for k in keys]
    chunks = [
        client.encode(texts[i : i + EMBEDDING_BATCH_SIZE * 16], "passage")
        for i in range(0, len(texts), EMBEDDING_BATCH_SIZE * 16)
    ]
    matrix = np.vstack(chunks)
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        np.save(cache, matrix)
    return keys, matrix


class EmbeddingMatcher:
    stage = "embedding"

    def __init__(
        self,
        master: MasterTable,
        client: EmbeddingClient,
        threshold: float = EMBEDDING_THRESHOLD,
        cache_dir: Path | None = EMBEDDING_CACHE_DIR,
    ) -> None:
        self.master = master
        self.client = client
        self.threshold = threshold
        self.keys, self.matrix = build_index(master, client, cache_dir)

    def top(self, raws: list[str], limit: int = 5) -> list[list[tuple[str, float]]]:
        """원문마다 (마스터 키, 코사인 유사도) 상위 목록. 튜닝 스크립트도 쓴다."""
        queries = self.client.encode(raws, "query")
        sims = queries @ self.matrix.T
        out = []
        for row in sims:
            idx = np.argpartition(-row, min(limit, len(row) - 1))[:limit]
            idx = idx[np.argsort(-row[idx])]
            out.append([(self.keys[i], float(row[i])) for i in idx])
        return out

    def match(self, raw: str) -> MatchResult | None:
        if not normalize_key(raw):
            return None
        found = self.top([raw])[0]
        top_key, top_score = found[0]
        if top_score < self.threshold:
            return None
        _via, ids = self.master.lookup(top_key)  # type: ignore[misc]
        alternatives = list(ids[1:])
        uncertain = len(ids) > 1 or top_score < self.threshold + EMBEDDING_UNCERTAIN_BAND
        for other_key, other_score in found[1:]:
            _via, other_ids = self.master.lookup(other_key)  # type: ignore[misc]
            if set(other_ids) <= set(ids):
                continue
            if top_score - other_score < EMBEDDING_MARGIN:
                uncertain = True
                alternatives += [i for i in other_ids if i not in ids and i not in alternatives]
        return MatchResult(
            raw=raw,
            ingredient_id=ids[0],
            stage="embedding",
            score=top_score,
            is_uncertain=uncertain,
            alternative_ids=tuple(alternatives),
            matched_via=f"embedding_{self.client.model_name}",
        )
