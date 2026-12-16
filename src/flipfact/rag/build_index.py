"""지식 문서를 벡터 인덱스로 만든다. (Phase 03 K6)

문서는 **반드시 `load_knowledge`로 읽는다.** 규칙을 어긴 문서가 하나라도 있으면
인덱스를 만들지 않는다(출처 없는 문장을 인덱스에 넣지 않는다, CLAUDE.md). 우회 옵션은 없다.
"""

from collections.abc import Collection
from pathlib import Path

from flipfact.clients.embedding import EmbeddingClient
from flipfact.clients.vector_store import VectorStore
from flipfact.config import KNOWLEDGE_DIR
from flipfact.rag.chunking import Strategy, chunk_docs
from flipfact.rag.knowledge import load_knowledge


def build_index(
    embedder: EmbeddingClient,
    store: VectorStore,
    *,
    directory: Path = KNOWLEDGE_DIR,
    strategy: Strategy = "section",
    known_ingredient_ids: Collection[str] | None = None,
) -> int:
    """인덱스를 처음부터 다시 만들고 넣은 chunk 수를 돌려준다. 같은 입력이면 같은 인덱스다."""
    docs = load_knowledge(directory, known_ingredient_ids=known_ingredient_ids)
    chunks = chunk_docs(docs, strategy)
    store.reset()
    if chunks:
        vectors = embedder.encode([c.text for c in chunks], "passage")
        store.add(
            [c.chunk_id for c in chunks],
            vectors,
            [c.text for c in chunks],
            [c.metadata() for c in chunks],
        )
    return len(chunks)
