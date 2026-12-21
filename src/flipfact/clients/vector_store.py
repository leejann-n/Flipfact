"""벡터 저장소. 외부 라이브러리(ChromaDB) 호출은 여기에만 둔다.

저장소가 하는 일은 "벡터와 문서·메타데이터를 넣고, 벡터로 가까운 것을 찾되 메타데이터 조건으로 먼저
거르는 것"뿐이다. 검색 전략(어떤 필터를 거는가)은 `rag/retriever.py`가 정한다.
테스트에서는 `InMemoryVectorStore`를 쓰고 ChromaDB를 부르지 않는다.

ChromaDB는 열거나 색인을 읽을 때 자기 파일을 다시 쓴다(내용은 같고 바이트만 달라진다. Phase 07 U7,
ADR-038). 그래서 `ChromaVectorStore`는 기본이 **읽기 모드**이고, 원본 폴더를 열지 않고 임시
복사본을 연다. 원본을 바꾸는 것은 색인을 만드는 `writable=True`뿐이다.
"""

import os
import shutil
import tempfile
import weakref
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


def _copy_writable(source: Path, target: Path) -> None:
    """폴더를 복사하되 권한은 물려받지 않는다. 원본이 읽기 전용이어도 복사본은 쓸 수 있어야 한다."""
    shutil.copytree(source, target, copy_function=shutil.copyfile)
    for dirpath, _dirs, files in os.walk(target):
        os.chmod(dirpath, 0o700)
        for name in files:
            os.chmod(os.path.join(dirpath, name), 0o600)


def _release(client: Any, copy: "tempfile.TemporaryDirectory[str] | None") -> None:
    """클라이언트를 먼저 닫고(열린 파일이 있으면 Windows에서 못 지운다) 임시 복사본을 지운다."""
    try:
        client.close()
    finally:
        if copy is not None:
            copy.cleanup()


class ReadOnlyStoreError(RuntimeError):
    """읽기 모드의 저장소에 쓰려고 했다. 쓰면 임시 복사본에만 남고 사라지므로 막는다."""


class ChromaVectorStore:
    """ChromaDB 저장소.

    - 읽기 모드(기본): `path`를 임시 폴더로 복사해 복사본을 연다. 원본은 읽기만 하고 바뀌지 않는다.
      인스턴스마다 복사본이 따로라서 서버·게이트·UI가 동시에 열어도 부딪치지 않는다.
    - 쓰기 모드(`writable=True`): `path`를 직접 연다. 색인을 만드는 스크립트만 쓴다.
    """

    def __init__(
        self,
        path: Path = CHROMA_DIR,
        collection: str = CHROMA_COLLECTION,
        *,
        writable: bool = False,
    ) -> None:
        import chromadb

        self._writable = writable
        self._copy: tempfile.TemporaryDirectory[str] | None = None
        if writable:
            path.mkdir(parents=True, exist_ok=True)
            self._dir = path
        else:
            # 정리는 `_release`가 한다. 그래도 못 지운 것(열린 파일)은 무시한다(Windows).
            self._copy = tempfile.TemporaryDirectory(
                prefix="flipfact-chroma-", ignore_cleanup_errors=True
            )
            self._dir = Path(self._copy.name) / "chroma"
            if path.exists():
                _copy_writable(path, self._dir)
            else:
                self._dir.mkdir()  # 없는 경로를 읽으려고 원본 자리에 폴더를 만들지 않는다
        self._client = chromadb.PersistentClient(path=str(self._dir))
        # 닫지 않고 끝나도(서버) 프로세스가 끝날 때 같은 정리를 한다. 정리는 한 번만 돈다.
        self._finalizer = weakref.finalize(self, _release, self._client, self._copy)
        self._name = collection
        self._collection = self._open()

    @property
    def working_dir(self) -> Path:
        """실제로 연 폴더. 읽기 모드에서는 임시 복사본이다."""
        return self._dir

    def close(self) -> None:
        """클라이언트를 닫고 임시 복사본을 지운다. 두 번 불러도 된다."""
        self._finalizer()

    def _require_writable(self) -> None:
        if not self._writable:
            raise ReadOnlyStoreError(
                "읽기 모드 저장소에는 쓸 수 없다. writable=True로 열어야 한다."
            )

    def _open(self) -> Any:
        # 코사인 거리로 색인한다. 임베딩이 이미 정규화되어 있어 내적과 같은 순위가 된다.
        return self._client.get_or_create_collection(self._name, metadata={"hnsw:space": "cosine"})

    def reset(self) -> None:
        self._require_writable()
        self._client.delete_collection(self._name)
        self._collection = self._open()

    def add(
        self,
        ids: Sequence[str],
        vectors: np.ndarray,
        documents: Sequence[str],
        metadatas: Sequence[Metadata],
    ) -> None:
        self._require_writable()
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
