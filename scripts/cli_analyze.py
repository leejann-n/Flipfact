"""성분표 텍스트를 분석한다: 정규화 → 규정 검사 → 관련 지식. LLM을 쓰지 않는다. (K9, M1 데모)

실행: uv run python scripts/cli_analyze.py "정제수, 글리세린, 페녹시에탄올, 황색5호"
      uv run python scripts/cli_analyze.py --file 성분표.txt [--all-knowledge]
지식 검색에는 `scripts/build_knowledge_index.py`로 만든 인덱스가 필요하다(없으면 지식은 건너뛴다).
"""

import argparse
import sys
from pathlib import Path

from flipfact.analyze import analyze_text, format_analysis
from flipfact.clients.embedding import SentenceTransformerClient
from flipfact.clients.vector_store import ChromaVectorStore
from flipfact.config import CHROMA_DIR, EMBEDDING_MODEL
from flipfact.normalize.embedding import EmbeddingMatcher
from flipfact.normalize.exact import ExactMatcher
from flipfact.normalize.fuzzy import FuzzyMatcher
from flipfact.normalize.master import MasterTable
from flipfact.normalize.pipeline import NormalizationPipeline
from flipfact.rag.retriever import Retriever
from flipfact.regulation.factory import build_checker


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description="성분표 분석 (LLM 없음)")
    parser.add_argument("text", nargs="?", help="성분표 텍스트")
    parser.add_argument("--file", type=Path, help="성분표가 든 텍스트 파일")
    parser.add_argument("--all-knowledge", action="store_true")
    args = parser.parse_args(argv)
    text = args.file.read_text(encoding="utf-8") if args.file else args.text
    if not text:
        parser.error("성분표 텍스트나 --file이 필요하다")
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]

    master = MasterTable()
    embedder = SentenceTransformerClient(EMBEDDING_MODEL)
    normalizer = NormalizationPipeline(
        [ExactMatcher(master), FuzzyMatcher(master), EmbeddingMatcher(master, embedder)]
    )
    retriever = Retriever(embedder, ChromaVectorStore()) if CHROMA_DIR.exists() else None
    analysis = analyze_text(
        text, normalizer, build_checker(), retriever, all_knowledge=args.all_knowledge
    )
    print(format_analysis(analysis))


if __name__ == "__main__":
    main(sys.argv[1:])
