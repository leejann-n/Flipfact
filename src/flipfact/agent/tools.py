# ruff: noqa: E501  (한국어 설명 줄 길이)
"""Phase 02·03의 결정적 함수를 그래프 노드가 쓰는 도구로 감싼다. 원래 함수는 고치지 않는다.

`analyze_text`가 한 번에 하던 일을 네 단계(extract → normalize → check_rules → retrieve)로 나눈 것이다.
네 단계를 이어 붙인 결과는 `analyze_text`와 같아야 하며, 테스트가 이를 확인한다. LLM은 쓰지 않는다.
"""

from collections.abc import Sequence

from flipfact.analyze import Analysis, Normalizer, TokenAnalysis, attach_knowledge
from flipfact.normalize.models import MatchResult
from flipfact.normalize.parser import IngredientToken, parse_ingredients
from flipfact.rag.retriever import Retriever
from flipfact.regulation.checker import RuleChecker
from flipfact.regulation.models import TokenInput


def extract_tokens(text: str) -> list[IngredientToken]:
    """텍스트 성분표를 토큰으로 나눈다. (이미지 입력은 Phase 06 OCR에서 이 자리에 붙는다)"""
    return parse_ingredients(text)


def normalize_tokens(
    tokens: Sequence[IngredientToken], normalizer: Normalizer
) -> list[MatchResult]:
    return [normalizer.match(t.text, t.alternatives) for t in tokens]


def check_tokens(
    tokens: Sequence[IngredientToken], matches: Sequence[MatchResult], checker: RuleChecker
) -> Analysis:
    report = checker.check(
        [TokenInput(raw=t.text, match=m) for t, m in zip(tokens, matches, strict=True)]
    )
    items = [
        TokenAnalysis(text=t.text, match=m, check=r)
        for t, m, r in zip(tokens, matches, report.tokens, strict=True)
    ]
    return Analysis(tokens=items, report=report)


def retrieve_knowledge(analysis: Analysis, retriever: Retriever | None) -> Analysis:
    """규정 검사에 걸린 토큰의 성분에 대해서만 지식을 찾는다(`analyze_text`와 같은 규칙)."""
    if retriever is not None:
        for item in analysis.tokens:
            attach_knowledge(item, retriever, all_knowledge=False)
    return analysis
