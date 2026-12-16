"""벡터 저장소. 외부 라이브러리(ChromaDB) 호출은 여기에만 둔다.

저장소가 하는 일은 "벡터와 문서·메타데이터를 넣고, 벡터로 가까운 것을 찾되 메타데이터 조건으로 먼저
거르는 것"뿐이다. 검색 전략(어떤 필터를 거는가)은 `rag/retriever.py`가 정한다.
테스트에서는 `InMemoryVectorStore`를 쓰고 ChromaDB를 부르지 않는다.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from pydantic import BaseModel

from flipfact.config import CHROMA_COLLECTION, CHROMA_DIR

Metadata = Mapping[str, str | int | float | bool]


class Hit(BaseModel):
    id: str
    document: str
    metadata: dict[str, Any]
    score: float  # 코사인 유사도(클수록 가깝다)


class VectorStore(Protocol):
    def reset(self) -> None: ...

    def add(
        self,
        ids: Sequence[str],
        vectors: np.ndarray,
        documents: Sequence[str],
        metadatas: Sequence[Metadata],
    ) -> None: ...

    def count(self) -> int: ...

    def query(
        self, vector: np.ndarray, k: int, where: Mapping[str, str] | None = None
    ) -> list[Hit]: ...


class InMemoryVectorStore:
    """테스트·실험용. 벡터는 길이 1로 정규화되어 있다고 보고 내적을 유사도로 쓴다."""

    def __init__(self) -> None:
        self._rows: list[tuple[str, np.ndarray, str, dict[str, Any]]] = []

    def reset(self) -> None:
        self._rows = []

    def add(
        self,
        ids: Sequence[str],
        vectors: np.ndarray,
        documents: Sequence[str],
        metadatas: Sequence[Metadata],
    ) -> None:
        for item_id, vector, document, metadata in zip(
            ids, vectors, documents, metadatas, strict=True
        ):
            self._rows.append((item_id, vector, document, dict(metadata)))

    def count(self) -> int:
        return len(self._rows)

    def query(
        self, vector: np.ndarray, k: int, where: Mapping[str, str] | None = None
    ) -> list[Hit]:
        rows = [
            r
            for r in self._rows
            if all(r[3].get(key) == value for key, value in (where or {}).items())
        ]
        scored = sorted(
            ((float(np.dot(vector, r[1])), r) for r in rows), key=lambda x: (-x[0], x[1][0])
        )
        return [Hit(id=r[0], document=r[2], metadata=r[3], score=score) for score, r in scored[:k]]


class ChromaVectorStore:
    def __init__(self, path: Path = CHROMA_DIR, collection: str = CHROMA_COLLECTION) -> None:
        import chromadb

        path.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(path))
        self._name = collection
        self._collection = self._open()

    def _open(self) -> Any:
        # 코사인 거리로 색인한다. 임베딩이 이미 정규화되어 있어 내적과 같은 순위가 된다.
        return self._client.get_or_create_collection(self._name, metadata={"hnsw:space": "cosine"})

    def reset(self) -> None:
        self._client.delete_collection(self._name)
        self._collection = self._open()

    def add(
        self,
        ids: Sequence[str],
        vectors: np.ndarray,
        documents: Sequence[str],
        metadatas: Sequence[Metadata],
    ) -> None:
        self._collection.add(
            ids=list(ids),
            embeddings=vectors.tolist(),
            documents=list(documents),
            metadatas=[dict(m) for m in metadatas],
        )

    def count(self) -> int:
        return int(self._collection.count())

    def query(
        self, vector: np.ndarray, k: int, where: Mapping[str, str] | None = None
    ) -> list[Hit]:
        if self.count() == 0:
            return []
        conditions = [{key: value} for key, value in (where or {}).items()]
        clause: dict[str, Any] | None = None
        if len(conditions) == 1:
            clause = conditions[0]
        elif conditions:
            clause = {"$and": conditions}
        found = self._collection.query(
            query_embeddings=[vector.tolist()],
            n_results=min(k, self.count()),
            where=clause,
        )
        return [
            Hit(id=i, document=d, metadata=m or {}, score=1.0 - float(dist))
            for i, d, m, dist in zip(
                found["ids"][0],
                found["documents"][0],
                found["metadatas"][0],
                found["distances"][0],
                strict=True,
            )
        ]
