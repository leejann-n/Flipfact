"""MCP 도구의 본체. MCP SDK를 모른다 (ADR-046).

판정은 모두 기존 함수가 한다. 여기서는 입력을 검사하고 응답 모양을 바꾸고 출처를 붙인다.
LLM·비전 클라이언트가 든 의존성은 받지 않는다(유료 호출 없음). 입력은 저장하지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import ValidationError

from flipfact import config
from flipfact.agent.graph import AgentDeps
from flipfact.agent.guardrails import check_medical, medical_notice
from flipfact.agent.tools import extract_tokens, normalize_tokens
from flipfact.analyze import NO_EVIDENCE, NOT_IDENTIFIED, TokenAnalysis
from flipfact.mcp_server.models import (
    CheckedIngredient,
    CheckResponse,
    CompareResponse,
    DataBasis,
    IngredientMatch,
    Knowledge,
    KnowledgeResponse,
    NormalizeResponse,
    RecallResponse,
    RoutineResponse,
)
from flipfact.normalize.models import MatchResult
from flipfact.personalize.wardrobe import Product, Wardrobe
from flipfact.rag.retriever import Evidence
from flipfact.service.analysis import AnalysisService, allergy_items
from flipfact.service.compare import compare_labels
from flipfact.service.ingredients import SOURCE_NOTE, IngredientDetail, SqliteIngredientReader
from flipfact.service.knowledge import ingredient_knowledge
from flipfact.service.models import AnalysisRequest, InvalidRequestError, Profile
from flipfact.service.recall import (
    RECALL_NO_DATA,
    RECALL_SCOPE,
    RECALL_SOURCE,
    RecallLookup,
)
from flipfact.service.wardrobe import WardrobeService


class FlipFactTools:
    def __init__(
        self,
        deps: AgentDeps,
        reader: SqliteIngredientReader,
        wardrobe: WardrobeService,
        *,
        recalls: RecallLookup | None = None,
    ) -> None:
        if deps.llm is not None or deps.judge_llm is not None or deps.ocr is not None:
            raise ValueError("MCP 도구는 유료 호출을 할 수 있는 의존성(LLM·OCR)을 받지 않는다")
        if deps.retriever is None:
            raise ValueError("지식 색인이 없다. `scripts/build_knowledge_index.py`로 먼저 만든다")
        self._deps, self._reader, self._wardrobe = deps, reader, wardrobe
        self._retriever = deps.retriever
        self._recalls = recalls or RecallLookup([], "")
        self._analysis = AnalysisService(deps)  # 입력 로그를 쓰는 설정이면 여기서 거부한다

    def normalize_ingredients(self, text: str, question: str | None = None) -> NormalizeResponse:
        tokens = extract_tokens(_text(text))
        matches = normalize_tokens(tokens, self._deps.normalizer)
        return NormalizeResponse(
            data=self._basis(),
            medical_notice=_notice(question),
            ingredients=[self._match(t.text, m) for t, m in zip(tokens, matches, strict=True)],
        )

    def check_regulations(
        self,
        text: str,
        question: str | None = None,
        allergies: Sequence[str] = (),
        pregnant_or_nursing: bool = False,
    ) -> CheckResponse:
        profile = Profile(
            pregnant_or_nursing=pregnant_or_nursing,
            allergies=[a for a in allergies if a.strip()],
        )
        report = self._analysis.analyze(
            AnalysisRequest(text=text, question=question, profile=profile, mode="deterministic")
        )
        return CheckResponse(
            data=self._basis(),
            medical_notice=report.medical_notice,
            summary=report.analysis.report.summary(),
            ingredients=[_checked(t) for t in report.analysis.tokens],
            allergies=allergy_items(
                profile.allergies,
                report.analysis.tokens,
                self._deps.normalizer,
                self._deps.same_ingredient,
            ),
            notes=report.profile_notes,
        )

    def search_ingredient_knowledge(
        self, ingredient: str, query: str | None = None
    ) -> KnowledgeResponse:
        name = _text(ingredient, config.SERVICE_MAX_ALLERGY_CHARS)
        if query is not None:
            query = _text(query)
        match = self._deps.normalizer.match(name)
        info = self._match(name, match)

        def respond(status: str, message: str, **extra: object) -> KnowledgeResponse:
            return KnowledgeResponse(
                data=self._basis(),
                medical_notice=_notice(query),
                status=status,  # type: ignore[arg-type]
                message=message,
                ingredient=info,
                **extra,  # type: ignore[arg-type]
            )

        if match.ingredient_id is None or match.is_uncertain:
            return respond("not_identified", NOT_IDENTIFIED, candidates=info.candidates)
        evidence = ingredient_knowledge(self._retriever, match.ingredient_id, query)
        if not evidence:
            return respond("no_evidence", NO_EVIDENCE)
        return respond("found", "지식 문서에서 찾았다", knowledge=[_knowledge(e) for e in evidence])

    def check_routine(
        self,
        products: Sequence[Product],
        allergies: Sequence[str] = (),
        pregnant_or_nursing: bool = False,
        question: str | None = None,
    ) -> RoutineResponse:
        if not products:
            raise InvalidRequestError("no_products", "제품을 하나 이상 보내 주세요.")
        try:
            wardrobe = Wardrobe(
                profile=Profile(
                    pregnant_or_nursing=pregnant_or_nursing,
                    allergies=[a for a in allergies if a.strip()],
                ),
                products=list(products),
            )
        except ValidationError:  # 검증 오류에는 입력 값이 들어 있어 옮기지 않는다
            raise InvalidRequestError(
                "invalid_wardrobe",
                f"제품은 {config.WARDROBE_MAX_PRODUCTS}개 이하, id는 서로 달라야 하고, "
                "알레르기 이름의 수와 길이에도 상한이 있습니다.",
            ) from None
        return RoutineResponse(
            data=self._basis(),
            medical_notice=_notice(question),
            report=self._wardrobe.check(wardrobe),
        )

    def compare_products(
        self,
        text_a: str,
        text_b: str,
        question: str | None = None,
        allergies: Sequence[str] = (),
        pregnant_or_nursing: bool = False,
    ) -> CompareResponse:
        profile = Profile(
            pregnant_or_nursing=pregnant_or_nursing,
            allergies=[a for a in allergies if a.strip()],
        )
        result = compare_labels(self._analysis, text_a, text_b, profile=profile, question=question)
        return CompareResponse(**dict(result), data=self._basis())

    def check_recall(self, product_name: str, question: str | None = None) -> RecallResponse:
        view = self._recalls.lookup(_text(product_name, config.RECALL_MAX_QUERY_CHARS))
        return RecallResponse(
            source=RECALL_SOURCE,
            scope=RECALL_SCOPE,
            message=view.result.message if view.result else RECALL_NO_DATA,
            available=view.available,
            snapshot=view.snapshot,
            total=view.total,
            open_count=view.open_count,
            result=view.result,
            medical_notice=_notice(question),
        )

    def ingredient(self, ingredient_id: str) -> IngredientDetail | None:
        return self._reader.get(ingredient_id)

    def _basis(self) -> DataBasis:
        info = self._reader.data_info()
        return DataBasis(
            source=SOURCE_NOTE,
            snapshot=info.snapshot,
            notice_no=info.notice_no,
            effective_date=info.effective_date,
        )

    def _match(self, text: str, match: MatchResult) -> IngredientMatch:
        ids = [match.ingredient_id, *match.alternative_ids] if match.ingredient_id else []
        names = {i: d.name_ko for i in ids if (d := self._reader.get(i)) is not None}
        return IngredientMatch(
            input=text,
            ingredient_id=match.ingredient_id,
            source_id=match.ingredient_id,
            name_ko=names.get(match.ingredient_id or ""),
            stage=match.stage,
            uncertain=match.is_uncertain,
            candidates=list(dict.fromkeys(names.values())) if match.is_uncertain else [],
        )


def _text(text: str, limit: int = config.SERVICE_MAX_TEXT_CHARS) -> str:
    text = text.strip()
    if not text:
        raise InvalidRequestError("empty_text", "입력이 비어 있습니다.")
    if len(text) > limit:
        raise InvalidRequestError("text_too_long", f"입력은 {limit}자 이하로 보내 주세요.")
    return text


def _notice(question: str | None) -> str | None:
    return medical_notice(check_medical(question))


def _knowledge(evidence: Evidence) -> Knowledge:
    return Knowledge(
        source_id=evidence.chunk_id,
        section=evidence.section,
        text=evidence.text,
        urls=evidence.source_urls,
    )


def _checked(token: TokenAnalysis) -> CheckedIngredient:
    return CheckedIngredient(
        input=token.text,
        status=token.check.status,
        ingredient_id=None if token.match.is_uncertain else token.match.ingredient_id,
        reason=token.check.reason,
        candidates=token.check.candidates,
        violations=token.check.violations,
        knowledge=[_knowledge(e) for e in token.evidence],
    )
