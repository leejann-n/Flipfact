"""성분 하나의 지식 근거를 찾는다. MCP와 Q&A가 같은 호출을 쓴다."""

from __future__ import annotations

from flipfact.analyze import KNOWLEDGE_QUERY
from flipfact.rag.retriever import Evidence, Retriever
from flipfact.rag.section_router import route_section


def ingredient_knowledge(
    retriever: Retriever, ingredient_id: str, query: str | None = None
) -> list[Evidence]:
    """검색 평가와 같은 호출이다: 성분으로 거르고, 질문이 섹션을 가리키면 섹션으로도 거른다."""
    result = retriever.retrieve(
        query or KNOWLEDGE_QUERY,
        ingredient_ids=[ingredient_id],
        section=route_section(query) if query else None,
    )
    return list(result.evidence)
