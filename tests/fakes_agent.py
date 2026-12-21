"""서비스·API·UI 테스트가 같이 쓰는 가짜 부품. 실제 LLM·OCR·모델을 부르지 않는다.

`test_agent_graph.py`의 것과 같은 규칙 두 개(페녹시에탄올 제한, 메탄올 금지)와 지식 문서 하나로
에이전트 전체 경로를 돌린다.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from flipfact.agent.graph import AgentDeps
from flipfact.agent.models import DraftClaim, DraftOutput
from flipfact.agent.verify import JudgeOutput, Verdict
from flipfact.clients.embedding import FakeEmbeddingClient
from flipfact.clients.llm import FakeLLM
from flipfact.clients.vector_store import InMemoryVectorStore
from flipfact.normalize.models import MatchResult
from flipfact.ocr.base import OcrEngine, OcrOutput
from flipfact.rag.build_index import build_index
from flipfact.rag.retriever import Retriever
from flipfact.regulation.checker import RuleChecker
from flipfact.regulation.index import RuleRecord

TEXT = "정제수, 페녹시에탄올, 메탄올"
IDS = {"페녹시에탄올": "i1", "메탄올": "i9"}
KNOWLEDGE = """\
ingredient_id: i1
name_ko: 페녹시에탄올
sections:
  regulation:
    - text: 페녹시에탄올의 사용한도는 1.0%이다.
      source_url: https://law.example.kr/x
      source_title: 고시
      accessed: 2026-12-15
      evidence_locator: 별표
"""


def _rule(rule_id: str, annex: int, seq: int, name: str, limit: str | None = None) -> RuleRecord:
    return RuleRecord(
        id=rule_id,
        source_id=f"고시 별표 {annex} #{seq}",
        law_name="규정",
        notice_no="n",
        effective_date="2026-03-18",
        annex=annex,
        category="보존제" if annex == 2 else "",
        seq=seq,
        name=name,
        limit_raw=limit,
    )


RULES = [_rule("a2-1", 2, 1, "페녹시에탄올", "1.0%"), _rule("a1-1", 1, 1, "메탄올")]


class FakeNormalizer:
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        ingredient_id = IDS.get(raw)
        return MatchResult(
            raw=raw,
            ingredient_id=ingredient_id,
            stage="exact" if ingredient_id else "none",
            score=1.0 if ingredient_id else 0.0,
        )


class FakeOcr(OcrEngine):
    """준비한 글을 돌려준다. 받은 사진의 크기를 기록한다."""

    name = "fake-ocr"

    def __init__(self, text: str = TEXT) -> None:
        self._text = text
        self.seen_sizes: list[tuple[int, int]] = []

    def read(self, image: Image.Image) -> OcrOutput:
        self.seen_sizes.append(image.size)
        return OcrOutput(text=self._text, latency_seconds=0.0)


def make_retriever(directory: Path) -> Retriever:
    (directory / "i1.yaml").write_text(KNOWLEDGE, encoding="utf-8")
    store, embedder = InMemoryVectorStore(), FakeEmbeddingClient()
    build_index(embedder, store, directory=directory)
    return Retriever(embedder, store)


def make_deps(
    retriever: Retriever | None,
    llm: FakeLLM | None,
    judge: FakeLLM | None = None,
    **kw,  # type: ignore[no-untyped-def]
) -> AgentDeps:
    checker = RuleChecker(RULES, master_names={"i1": "페녹시에탄올", "i9": "메탄올"})
    return AgentDeps(
        normalizer=FakeNormalizer(),
        checker=checker,
        retriever=retriever,
        llm=llm,
        judge_llm=judge,
        **kw,
    )


def claim(text: str, ids: list[str], polarity: str = "caution") -> DraftClaim:
    return DraftClaim(text=text, polarity=polarity, source_ids=ids)  # type: ignore[arg-type]


GOOD = DraftOutput(
    claims=[
        claim("페녹시에탄올은 별표 2 제한 항목이며 사용한도는 1.0%이다.", ["R1", "K1"]),
        claim("메탄올은 별표 1 금지 항목에 해당한다.", ["R2"]),
    ]
)
INCOMPLETE = DraftOutput(claims=[claim("페녹시에탄올은 별표 2 제한 항목이다.", ["R1"])])


def supported(*indices: int) -> JudgeOutput:
    return JudgeOutput(verdicts=[Verdict(index=i, supported=True, reason="ok") for i in indices])


def jpeg_bytes(size: tuple[int, int] = (40, 30), orientation: int | None = None) -> bytes:
    """업로드 사진 대용 JPEG 바이트. `orientation`은 EXIF 회전 값(6 = 시계 방향 90도)."""
    buffer = io.BytesIO()
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    Image.new("RGB", size, "white").save(buffer, "JPEG", exif=exif)
    return buffer.getvalue()
