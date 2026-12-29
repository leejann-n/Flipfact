"""MCP 도구의 본체(`FlipFactTools`) 테스트 (ADR-046). MCP SDK 없이 함수만 본다. 실제 호출 없음."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from fakes_agent import TEXT, FakeNormalizer, make_deps, make_retriever
from flipfact.clients.llm import FakeLLM
from flipfact.ingest.recalls import RecallRecord
from flipfact.mcp_server.tools import FlipFactTools
from flipfact.normalize.models import MatchResult
from flipfact.personalize.wardrobe import Product, ProductType
from flipfact.regulation.checker import RuleChecker
from flipfact.service.analysis import ALLERGY_SCOPE_NOTE, AnalysisService
from flipfact.service.ingredients import SqliteIngredientReader
from flipfact.service.models import AnalysisRequest, InvalidRequestError, Profile
from flipfact.service.recall import RecallLookup
from flipfact.service.wardrobe import build_wardrobe_service
from test_service_ingredients import db_path  # noqa: F401  (임시 마스터 DB fixture)


class Normalizer(FakeNormalizer):
    """`…류`는 불확실하게 페녹시에탄올로 맞춘다."""

    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        if raw == "페녹시에탄올류":
            return MatchResult(
                raw=raw, ingredient_id="i1", stage="fuzzy", score=0.8, is_uncertain=True
            )
        return super().match(raw, alternatives)


@pytest.fixture
def deps(tmp_path: Path):  # type: ignore[no-untyped-def]
    built = make_deps(make_retriever(tmp_path), None)
    built.normalizer = Normalizer()
    return built


@pytest.fixture
def tools(deps, db_path: Path) -> FlipFactTools:  # type: ignore[no-untyped-def]  # noqa: F811
    checker: RuleChecker = deps.checker
    return FlipFactTools(
        deps,
        SqliteIngredientReader(db_path, checker),
        build_wardrobe_service(deps.normalizer, lambda a, b: a == b),
    )


def product(pid: str, *ingredients: str, **kwargs) -> Product:  # type: ignore[no-untyped-def]
    base = {"id": pid, "name": f"제품{pid}", "slots": ["am"]}
    return Product(
        product_type=ProductType.LEAVE_ON_SKIN, ingredients=list(ingredients), **(base | kwargs)
    )


def by_name(response):  # type: ignore[no-untyped-def]
    return {i.input: i for i in response.ingredients}


# --- 유료 호출 없음 ----------------------------------------------------------


@pytest.mark.parametrize("field", ["llm", "judge_llm", "ocr"])
def test_tools_refuse_dependencies_that_could_cost_money(deps, db_path, field) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    setattr(deps, field, FakeLLM([]))
    with pytest.raises(ValueError, match="유료"):
        FlipFactTools(deps, SqliteIngredientReader(db_path, deps.checker), None)  # type: ignore[arg-type]


def test_tools_refuse_to_start_without_the_knowledge_index(deps, db_path) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    deps.retriever = None
    with pytest.raises(ValueError, match="색인"):
        FlipFactTools(deps, SqliteIngredientReader(db_path, deps.checker), None)  # type: ignore[arg-type]


# --- 정규화 ------------------------------------------------------------------


def test_normalize_gives_the_master_record_as_source(tools: FlipFactTools) -> None:
    response = tools.normalize_ingredients("페녹시에탄올, 페녹시에탄올류, 알수없음")

    found, unsure, missing = response.ingredients
    assert (found.name_ko, found.source_id, found.uncertain) == ("페녹시에탄올", "i1", False)
    assert unsure.uncertain and unsure.source_id == "i1"
    assert (missing.ingredient_id, missing.source_id) == (None, None)
    assert response.data.snapshot == "20261215" and response.data.source


# --- 규정 검사 -----------------------------------------------------------------


def test_every_violation_and_knowledge_has_a_source(tools: FlipFactTools) -> None:
    response = tools.check_regulations(TEXT)

    items = by_name(response)
    assert items["메탄올"].violations[0].source_id == "고시 별표 1 #1"
    assert items["메탄올"].violations[0].notice_no == "n"
    assert items["메탄올"].violations[0].effective_date == "2026-03-18"
    knowledge = items["페녹시에탄올"].knowledge[0]
    assert knowledge.source_id and knowledge.urls == ["https://law.example.kr/x"]
    assert items["정제수"].violations == []


def test_check_gives_the_same_judgement_as_the_web_service(deps, tools) -> None:  # type: ignore[no-untyped-def]
    web = AnalysisService(deps).analyze(AnalysisRequest(text=TEXT, mode="deterministic"))
    response = tools.check_regulations(TEXT)

    assert response.summary == web.analysis.report.summary()
    assert [i.status for i in response.ingredients] == [t.check.status for t in web.analysis.tokens]
    assert [v.source_id for i in response.ingredients for v in i.violations] == [
        v.source_id for t in web.analysis.tokens for v in t.check.violations
    ]


@pytest.mark.parametrize(
    ("label", "allergy", "status"),
    [
        (TEXT, "페녹시에탄올", "found"),
        (TEXT, "페녹시에탄올류", "uncertain"),
        (TEXT, "알수없음", "unrecognized"),
        ("정제수, 메탄올", "페녹시에탄올", "none"),
    ],
)
def test_allergy_has_the_four_states_of_the_web(deps, tools, label, allergy, status) -> None:  # type: ignore[no-untyped-def]
    response = tools.check_regulations(label, allergies=[allergy])
    web = AnalysisService(deps).analyze(
        AnalysisRequest(text=label, profile=Profile(allergies=[allergy]), mode="deterministic")
    )

    assert [a.status for a in response.allergies] == [status]
    assert response.notes == web.profile_notes
    assert response.allergies[0].message == web.profile_notes[-1]
    assert ALLERGY_SCOPE_NOTE in response.notes


def test_blank_allergy_names_are_ignored(tools: FlipFactTools) -> None:
    response = tools.check_regulations(TEXT, allergies=["  "])
    assert response.allergies == [] and response.notes == []


def test_medical_question_adds_the_same_notice_and_keeps_the_facts(deps, tools) -> None:  # type: ignore[no-untyped-def]
    response = tools.check_regulations(TEXT, question="임신 중인데 써도 되나요?")
    web = AnalysisService(deps).analyze(
        AnalysisRequest(text=TEXT, question="임신 중인데 써도 되나요?", mode="deterministic")
    )

    assert response.medical_notice == web.medical_notice and response.medical_notice
    assert response.ingredients and response.disclaimer


@pytest.mark.parametrize("text", ["", "   ", "가" * 5001])
def test_bad_text_is_rejected_without_echoing_it(tools: FlipFactTools, text: str) -> None:
    for call in (tools.check_regulations, tools.normalize_ingredients):
        with pytest.raises(InvalidRequestError) as error:
            call(text)
        assert "가가가" not in error.value.message


# --- 지식 검색 ------------------------------------------------------------------


def test_knowledge_search_returns_chunks_with_sources(tools: FlipFactTools) -> None:
    response = tools.search_ingredient_knowledge("페녹시에탄올", "사용한도가 얼마야?")

    assert response.status == "found" and response.ingredient.source_id == "i1"
    assert response.knowledge[0].source_id and response.knowledge[0].urls


def test_knowledge_search_does_not_guess_for_an_uncertain_name(tools: FlipFactTools) -> None:
    response = tools.search_ingredient_knowledge("페녹시에탄올류")

    assert response.status == "not_identified" and response.knowledge == []
    assert response.candidates == ["페녹시에탄올"]


def test_knowledge_search_says_there_is_no_official_evidence(tools: FlipFactTools) -> None:
    response = tools.search_ingredient_knowledge("메탄올")

    assert response.status == "no_evidence" and response.knowledge == []
    assert "공식 근거 없음" in response.message


def test_knowledge_search_guards_the_query(tools: FlipFactTools) -> None:
    response = tools.search_ingredient_knowledge("페녹시에탄올", "아토피 치료에 좋아?")
    assert response.medical_notice


# --- 루틴 -----------------------------------------------------------------------


def test_routine_matches_the_service_and_carries_sources(deps, tools) -> None:  # type: ignore[no-untyped-def]
    products = [product("a", "글라이콜릭애씨드", "페녹시에탄올")]
    response = tools.check_routine(products, allergies=["페녹시에탄올류"], question="임신 중이야")

    assert [a.status for a in response.report.allergies] == ["uncertain"]
    assert response.medical_notice
    assert all(n.source_url and n.rule_id for n in response.report.routine)


def test_routine_rejects_bad_input_without_echoing_it(tools: FlipFactTools) -> None:
    with pytest.raises(InvalidRequestError) as error:
        tools.check_routine([product("a", "정제수"), product("a", "비밀성분")])
    assert "비밀성분" not in error.value.message

    with pytest.raises(InvalidRequestError):
        tools.check_routine([])


# --- 성분 상세 -----------------------------------------------------------------


def test_ingredient_detail_reuses_the_reader(tools: FlipFactTools) -> None:
    detail = tools.ingredient("i1")

    assert detail is not None and detail.regulation[0].source_id and detail.source
    assert tools.ingredient("없는id") is None


def test_recall_returns_the_record_and_its_source(deps, db_path: Path) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    record = RecallRecord(
        source_id="recall:1",
        item_name="가상크림",
        company="가상업체",
        reason="자진회수",
        command_date="20260101",
        open_end_date="20290101",
        make_no="A1",
        note="",
    )
    lookup = RecallLookup([record], "20261229", today=lambda: date(2026, 12, 29))
    built = FlipFactTools(
        deps,
        SqliteIngredientReader(db_path, deps.checker),
        build_wardrobe_service(deps.normalizer, lambda a, b: a == b),
        recalls=lookup,
    )

    found = built.check_recall("가상 크림")

    assert found.result is not None
    assert found.result.candidates[0].record.source_id == "recall:1"
    assert (found.total, found.open_count, found.snapshot) == (1, 1, "20261229")
    assert found.message == found.result.message
    with pytest.raises(InvalidRequestError):
        built.check_recall("   ")
