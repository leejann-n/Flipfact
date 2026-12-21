"""지식 문서를 ChromaDB 인덱스로 만든다. (K6)

실행: uv run python scripts/build_knowledge_index.py [section|claim]
결과: data/processed/chroma (gitignore). 문서가 규칙을 어기면 만들지 않고 에러로 끝난다.
"""

import sys

from flipfact.clients.embedding import SentenceTransformerClient
from flipfact.clients.vector_store import ChromaVectorStore
from flipfact.config import DB_PATH, EMBEDDING_MODEL
from flipfact.rag.build_index import build_index
from flipfact.regulation.index import load_master_names


def main(argv: list[str]) -> None:
    strategy = argv[1] if len(argv) > 1 else "section"
    if strategy not in ("section", "claim"):
        raise SystemExit("전략은 section 또는 claim이다")
    store = ChromaVectorStore(writable=True)  # 색인을 만드는 일이라 원본에 직접 쓴다
    count = build_index(
        SentenceTransformerClient(EMBEDDING_MODEL),
        store,
        strategy=strategy,  # type: ignore[arg-type]
        known_ingredient_ids=set(load_master_names(DB_PATH)),
    )
    print(f"{strategy} 전략으로 chunk {count}개를 인덱싱했다 (저장소 {store.count()}개)")
    store.close()


if __name__ == "__main__":
    main(sys.argv)
