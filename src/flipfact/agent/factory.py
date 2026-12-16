# ruff: noqa: E501  (한국어 설명 줄 길이)
"""CLI·API가 에이전트 의존성을 같은 방식으로 만들게 하는 조립 함수. 실제 모델(임베딩)을 불러온다."""

from pathlib import Path

from flipfact import config
from flipfact.agent.graph import AgentDeps
from flipfact.clients.embedding import SentenceTransformerClient
from flipfact.clients.llm import LLMClient
from flipfact.clients.vector_store import ChromaVectorStore
from flipfact.normalize.embedding import EmbeddingMatcher
from flipfact.normalize.exact import ExactMatcher
from flipfact.normalize.fuzzy import FuzzyMatcher
from flipfact.normalize.master import MasterTable
from flipfact.normalize.pipeline import NormalizationPipeline
from flipfact.rag.retriever import Retriever
from flipfact.regulation.factory import build_checker


def build_agent_deps(
    llm: LLMClient | None, judge_llm: LLMClient | None, *, guard_log_path: Path | None = None
) -> AgentDeps:
    master = MasterTable()
    embedder = SentenceTransformerClient(config.EMBEDDING_MODEL)
    normalizer = NormalizationPipeline(
        [ExactMatcher(master), FuzzyMatcher(master), EmbeddingMatcher(master, embedder)]
    )
    retriever = Retriever(embedder, ChromaVectorStore()) if config.CHROMA_DIR.exists() else None
    return AgentDeps(
        normalizer=normalizer,
        checker=build_checker(),
        retriever=retriever,
        llm=llm,
        judge_llm=judge_llm,
        guard_log_path=guard_log_path,
    )
