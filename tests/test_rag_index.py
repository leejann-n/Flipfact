"""청킹, 인덱스 빌드, 검색(K6·K7) 테스트. 임베딩은 가짜, 저장소는 메모리를 쓴다."""

from pathlib import Path

import pytest

from flipfact.clients.embedding import FakeEmbeddingClient
from flipfact.clients.vector_store import ChromaVectorStore, InMemoryVectorStore
from flipfact.rag.build_index import build_index
from flipfact.rag.chunking import chunk_docs
from flipfact.rag.knowledge import KnowledgeError, load_knowledge
from flipfact.rag.retriever import Retriever

DOC = """\
ingredient_id: {id}
name_ko: {name}
sections:
  definition:
    - text: {name}의 정의 문장이다 {extra}.
      source_url: https://example.go.kr/{id}
      source_title: 출처
      accessed: 2026-12-15
      evidence_locator: 위치
  regulation:
    - text: {name}의 사용한도는 1%이다.
      source_url: https://law.example.kr/x
      source_title: 고시
      accessed: 2026-12-15
      evidence_locator: 별표
    - text: {name}은 영유아용 제품에 쓰지 않는다.
      source_url: https://law.example.kr/x
      source_title: 고시
      accessed: 2026-12-15
      evidence_locator: 별표
  function:
"""


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    for ingredient_id, name, extra in (
        ("i1", "페녹시에탄올", "방부"),
        ("i2", "토코페롤", "비타민"),
    ):
        text = DOC.format(id=ingredient_id, name=name, extra=extra)
        (tmp_path / f"{ingredient_id}.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def test_section_chunks_skip_empty_sections_and_keep_traceability(kb: Path) -> None:
    chunks = chunk_docs(load_knowledge(kb), "section")

    assert [c.chunk_id for c in chunks] == [
        "i1/definition",
        "i1/regulation",
        "i2/definition",
        "i2/regulation",
    ]  # function은 비어 있어 chunk가 없다
    regulation = chunks[1]
    assert regulation.text.startswith("페녹시에탄올 — 사용기준\n")
    assert regulation.claim_ids == "i1/regulation/0|i1/regulation/1"
    assert regulation.source_urls == "https://law.example.kr/x"  # 같은 출처는 한 번만


def test_claim_strategy_makes_one_chunk_per_claim(kb: Path) -> None:
    chunks = chunk_docs(load_knowledge(kb), "claim")

    assert len(chunks) == 6
    assert all("|" not in c.claim_ids for c in chunks)


def test_build_index_is_repeatable_and_rebuilds_from_scratch(kb: Path) -> None:
    store = InMemoryVectorStore()
    embedder = FakeEmbeddingClient()

    assert build_index(embedder, store, directory=kb) == 4
    assert build_index(embedder, store, directory=kb) == 4
    assert store.count() == 4  # 두 번 만들어도 쌓이지 않는다


def test_index_refuses_documents_that_break_the_rules(kb: Path) -> None:
    (kb / "i3.yaml").write_text(
        DOC.format(id="i3", name="가", extra="x").replace("https://example.go.kr/i3", "없음"),
        encoding="utf-8",
    )
    store = InMemoryVectorStore()

    with pytest.raises(KnowledgeError):
        build_index(FakeEmbeddingClient(), store, directory=kb)
    assert store.count() == 0  # 일부만 넣고 가지 않는다


def test_ingredient_filter_keeps_other_ingredients_out(kb: Path) -> None:
    store = InMemoryVectorStore()
    embedder = FakeEmbeddingClient()
    build_index(embedder, store, directory=kb)
    retriever = Retriever(embedder, store)

    result = retriever.retrieve("사용한도", ingredient_ids=["i2"], k=5)

    assert {e.ingredient_id for e in result.evidence} == {"i2"}
    assert result.without_knowledge == []
    assert all(e.source_urls for e in result.evidence)


def test_section_filter_and_unknown_ingredient_reports_no_knowledge(kb: Path) -> None:
    store = InMemoryVectorStore()
    embedder = FakeEmbeddingClient()
    build_index(embedder, store, directory=kb)

    result = Retriever(embedder, store).retrieve(
        "사용한도", ingredient_ids=["i1", "없는성분"], section="regulation", k=5
    )

    assert [e.chunk_id for e in result.evidence] == ["i1/regulation"]
    assert result.without_knowledge == ["없는성분"]  # 지어내지 않고 "근거 없음"으로 넘긴다


def test_without_filter_searches_the_whole_index(kb: Path) -> None:
    store = InMemoryVectorStore()
    embedder = FakeEmbeddingClient()
    build_index(embedder, store, directory=kb)

    result = Retriever(embedder, store).retrieve("페녹시에탄올 사용한도", k=2)

    assert result.evidence[0].chunk_id == "i1/regulation"
    assert len(result.evidence) == 2


def test_real_chroma_store_matches_memory_store_ranking(kb: Path, tmp_path: Path) -> None:
    embedder = FakeEmbeddingClient()
    memory = InMemoryVectorStore()
    chroma = ChromaVectorStore(tmp_path / "chroma", "test_knowledge", writable=True)
    build_index(embedder, memory, directory=kb)
    build_index(embedder, chroma, directory=kb)

    for ids in (None, ["i1"], ["i1", "i2"]):
        # 점수가 같은 chunk의 순서는 저장소마다 다를 수 있어 전부 가져와 집합·점수열로 비교한다.
        a = Retriever(embedder, memory).retrieve("사용한도", ingredient_ids=ids, k=4)
        b = Retriever(embedder, chroma).retrieve("사용한도", ingredient_ids=ids, k=4)
        assert {e.chunk_id for e in a.evidence} == {e.chunk_id for e in b.evidence}
        assert [round(e.score, 4) for e in a.evidence] == [round(e.score, 4) for e in b.evidence]
    assert chroma.count() == 4
    build_index(embedder, chroma, directory=kb)
    assert chroma.count() == 4
