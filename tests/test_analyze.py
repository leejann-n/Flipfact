"""성분표 분석(K9) 테스트. 정규화기는 가짜, 검색은 메모리 저장소다."""

from pathlib import Path

from flipfact.analyze import NO_EVIDENCE, analyze_text, format_analysis
from flipfact.clients.embedding import FakeEmbeddingClient
from flipfact.clients.vector_store import InMemoryVectorStore
from flipfact.normalize.models import MatchResult
from flipfact.rag.build_index import build_index
from flipfact.rag.retriever import Retriever
from flipfact.regulation.checker import RuleChecker
from flipfact.regulation.index import RuleRecord

RULES = [
    RuleRecord(
        id="a2-1",
        source_id="고시 별표 2 #1",
        law_name="규정",
        notice_no="n",
        effective_date="2026-03-18",
        annex=2,
        category="보존제",
        seq=1,
        name="페녹시에탄올",
        limit_raw="1.0%",
    ),
    RuleRecord(
        id="a1-1",
        source_id="고시 별표 1 #1",
        law_name="규정",
        notice_no="n",
        effective_date="2026-03-18",
        annex=1,
        category="",
        seq=1,
        name="메탄올",
    ),
]
IDS = {"페녹시에탄올": "i1", "메탄올": "i9"}


class FakeNormalizer:
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        ingredient_id = IDS.get(raw)
        return MatchResult(
            raw=raw,
            ingredient_id=ingredient_id,
            stage="exact" if ingredient_id else "none",
            score=1.0 if ingredient_id else 0.0,
        )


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


def setup(tmp_path: Path) -> Retriever:
    (tmp_path / "i1.yaml").write_text(KNOWLEDGE, encoding="utf-8")
    store, embedder = InMemoryVectorStore(), FakeEmbeddingClient()
    build_index(embedder, store, directory=tmp_path)
    return Retriever(embedder, store)


def test_flagged_tokens_get_knowledge_or_explicit_no_evidence(tmp_path: Path) -> None:
    retriever = setup(tmp_path)

    analysis = analyze_text(
        "정제수, 페녹시에탄올, 메탄올", FakeNormalizer(), RuleChecker(RULES), retriever
    )
    text = format_analysis(analysis)

    by_text = {t.text: t for t in analysis.tokens}
    assert by_text["정제수"].check.status == "no_hit"
    assert by_text["정제수"].evidence == [] and not by_text["정제수"].no_knowledge
    assert by_text["페녹시에탄올"].evidence[0].source_urls == ["https://law.example.kr/x"]
    assert by_text["메탄올"].no_knowledge  # 식별됐지만 지식 문서가 없다
    assert f"지식: {NO_EVIDENCE}" in text
    assert "사용한도: 1.0%" in text
    assert "근거: 고시 별표 2 #1" in text
    assert "찾지 못했다는 것이 안전하다는 뜻은 아니다" in text


def test_works_without_retriever_and_reports_out_of_scope() -> None:
    analysis = analyze_text("황색5호, 메탄올", FakeNormalizer(), RuleChecker(RULES))
    text = format_analysis(analysis)

    assert all(t.evidence == [] for t in analysis.tokens)
    assert "별표 1·2 검사 범위 밖" in text
    assert "□ 황색5호" in text


def test_rule_confirmed_token_without_normalization_says_no_evidence_not_unidentified(
    tmp_path: Path,
) -> None:
    """이름으로 확정된 규칙이 있으면 정규화를 못 해도 "식별 못 함"이 아니다(ADR-021).

    그 규칙에 연결된 지식 문서가 없으면 "공식 근거 없음"이다.
    """
    retriever = setup(tmp_path)

    analysis = analyze_text("메탄올", _Unidentified(), RuleChecker(RULES), retriever)
    text = format_analysis(analysis)

    item = analysis.tokens[0]
    assert item.knowledge_via_rule and item.no_knowledge and not item.not_identified
    assert f"지식: {NO_EVIDENCE}" in text


def test_rule_confirmed_token_finds_knowledge_through_the_rule_link(tmp_path: Path) -> None:
    (tmp_path / "i1.yaml").write_text(KNOWLEDGE, encoding="utf-8")
    store, embedder = InMemoryVectorStore(), FakeEmbeddingClient()
    build_index(embedder, store, directory=tmp_path)
    retriever = Retriever(embedder, store, {"a2-1": "i1"})  # 규칙 a2-1을 근거로 쓴 문서는 i1

    analysis = analyze_text("페녹시에탄올", _Unidentified(), RuleChecker(RULES), retriever)

    item = analysis.tokens[0]
    assert item.knowledge_via_rule
    assert item.evidence[0].source_urls == ["https://law.example.kr/x"]


def test_possible_only_token_without_confident_match_still_says_not_identified(
    tmp_path: Path,
) -> None:
    """이름·CAS로 확정되지 않은 토큰(가능성)은 규칙으로 지식을 찾지 않는다."""
    retriever = setup(tmp_path)
    checker = RuleChecker(RULES, master_names={"i1": "페녹시에탄올"}, uncertain_matches="flag")

    analysis = analyze_text("이상한성분", _UncertainNormalizer(), checker, retriever)
    text = format_analysis(analysis)

    item = analysis.tokens[0]
    assert item.check.status == "possible"
    assert item.not_identified and not item.knowledge_via_rule
    assert "지식: 성분을 확실히 식별하지 못해 지식을 찾지 않았다" in text


class _Unidentified:
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        return MatchResult(raw=raw, ingredient_id=None, stage="none", score=0.0)


class _UncertainNormalizer:
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        return MatchResult(
            raw=raw,
            ingredient_id="i1",
            stage="fuzzy",
            score=0.8,
            is_uncertain=True,
            alternative_ids=("i9",),
        )


def test_unchecked_tokens_are_listed_with_candidates_marked_as_reference() -> None:
    checker = RuleChecker(RULES, master_names={"i1": "페녹시에탄올", "i9": "메탄올"})

    analysis = analyze_text("이상한성분", _UncertainNormalizer(), checker)
    text = format_analysis(analysis)

    (item,) = analysis.unchecked()  # UI가 같은 자료를 쓸 수 있다
    assert item.check.candidates == ["페녹시에탄올", "메탄올"]
    assert "△ 검사하지 못함: 이상한성분" in text
    assert "후보: 페녹시에탄올, 메탄올 — 참고, 판정 아님" in text
    assert "[confirmed]" not in text and "[possible]" not in text  # 후보로 판정하지 않는다
