"""지식 검색기를 한 곳에서 조립한다. 에이전트와 CLI가 같은 조립을 쓴다."""

from flipfact import config
from flipfact.clients.embedding import EmbeddingClient
from flipfact.clients.vector_store import ChromaVectorStore
from flipfact.rag.knowledge import load_knowledge, rule_ingredient_map
from flipfact.rag.retriever import Retriever


def build_retriever(embedder: EmbeddingClient) -> Retriever | None:
    """벡터 색인이 없으면 None. 규칙 id → 지식 성분 id 표도 함께 붙인다(규칙 기준 검색, ADR-021)."""
    if not config.CHROMA_DIR.exists():
        return None
    docs = load_knowledge(config.KNOWLEDGE_DIR)
    return Retriever(embedder, ChromaVectorStore(), rule_ingredient_map(docs))
