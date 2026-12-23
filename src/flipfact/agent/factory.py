# ruff: noqa: E501  (한국어 설명 줄 길이)
"""CLI·API가 에이전트 의존성을 같은 방식으로 만들게 하는 조립 함수. 실제 모델(임베딩)을 불러온다."""

from pathlib import Path

from flipfact import config
from flipfact.agent.graph import AgentDeps
from flipfact.agent.prompts import load_prompt
from flipfact.clients.embedding import SentenceTransformerClient
from flipfact.clients.llm import LLMClient
from flipfact.clients.ocr_llm import VisionOcrEngine
from flipfact.clients.vision_llm import VisionClient
from flipfact.normalize.embedding import EmbeddingMatcher
from flipfact.normalize.exact import ExactMatcher
from flipfact.normalize.fuzzy import FuzzyMatcher
from flipfact.normalize.master import MasterTable
from flipfact.normalize.pipeline import NormalizationPipeline
from flipfact.ocr.base import OcrEngine
from flipfact.personalize.allergy import SameIngredient
from flipfact.rag.factory import build_retriever
from flipfact.regulation.factory import build_checker


def photo_ocr_engine(vision: VisionClient) -> OcrEngine:
    """사진 입력용 OCR: 채택한 b(Haiku 비전, 긴 변 2576px)다(ADR-033). 크기 제한은 엔진의 기본값이다."""
    return VisionOcrEngine(vision, load_prompt(config.OCR_PHOTO_PROMPT))


def build_agent_deps(
    llm: LLMClient | None,
    judge_llm: LLMClient | None,
    *,
    ocr: OcrEngine | None = None,
    guard_log_path: Path | None = None,
    verify_log_path: Path | None = None,
) -> AgentDeps:
    master = MasterTable()
    embedder = SentenceTransformerClient(config.EMBEDDING_MODEL)
    normalizer = NormalizationPipeline(
        [ExactMatcher(master), FuzzyMatcher(master), EmbeddingMatcher(master, embedder)]
    )
    retriever = build_retriever(embedder)
    return AgentDeps(
        normalizer=normalizer,
        checker=build_checker(),
        retriever=retriever,
        llm=llm,
        judge_llm=judge_llm,
        ocr=ocr,
        guard_log_path=guard_log_path,
        verify_log_path=verify_log_path,
        same_ingredient=SameIngredient.from_db(config.DB_PATH),
    )
