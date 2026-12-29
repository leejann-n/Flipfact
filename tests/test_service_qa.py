"""후속 질문에 근거를 보여주는 Q&A의 테스트. LLM을 쓰지 않는다."""

from pathlib import Path

import pytest

from fakes_agent import TEXT, make_deps, make_retriever
from flipfact.analyze import NO_EVIDENCE
from flipfact.service.analysis import AnalysisService
from flipfact.service.models import AnalysisRequest, InvalidRequestError
from flipfact.service.qa import ASK_WHICH, DialogState, answer_question


@pytest.fixture
def service(tmp_path: Path) -> AnalysisService:
    return AnalysisService(make_deps(make_retriever(tmp_path), None))


def analysed(service: AnalysisService, text: str = TEXT) -> DialogState:
    report = service.analyze(AnalysisRequest(text=text, mode="deterministic"))
    return DialogState(analysis=report.analysis)


def test_named_ingredient_shows_its_rule_and_knowledge_with_source_ids(service) -> None:  # type: ignore[no-untyped-def]
    answer = answer_question(service, "페녹시에탄올 알려줘", analysed(service))
    (item,) = answer.ingredients
    assert item.name == "페녹시에탄올"
    assert item.violations[0].source_id == "고시 별표 2 #1"
    assert item.knowledge and item.knowledge[0].chunk_id


def test_section_without_knowledge_abstains_but_keeps_the_rule(service) -> None:  # type: ignore[no-untyped-def]
    answer = answer_question(service, "페녹시에탄올 주의사항 알려줘", analysed(service))
    (item,) = answer.ingredients
    assert item.knowledge == [] and item.note == NO_EVIDENCE
    assert item.violations


def test_follow_up_refers_to_the_ingredient_asked_before(service) -> None:  # type: ignore[no-untyped-def]
    state = analysed(service)
    answer_question(service, "메탄올 알려줘", state)
    answer = answer_question(service, "그 성분은 왜 안 돼?", state)
    assert [i.name for i in answer.ingredients] == ["메탄올"]


def test_without_a_referent_it_asks_and_lists_flagged_ingredients(service) -> None:  # type: ignore[no-untyped-def]
    answer = answer_question(service, "그 성분은 왜 안 돼?", analysed(service))
    assert answer.ingredients == []
    assert ASK_WHICH in answer.message
    assert "메탄올" in answer.message


def test_ingredient_can_be_asked_without_a_previous_analysis(service) -> None:  # type: ignore[no-untyped-def]
    answer = answer_question(service, "메탄올은 써도 돼?", DialogState())
    assert [i.name for i in answer.ingredients] == ["메탄올"]


def test_medical_question_gets_the_fixed_notice_from_the_existing_guard(service) -> None:  # type: ignore[no-untyped-def]
    answer = answer_question(service, "임신 중인데 페녹시에탄올 괜찮아?", analysed(service))
    assert answer.medical_notice and "임신" in answer.medical_notice


def test_empty_question_is_rejected(service) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(InvalidRequestError):
        answer_question(service, "  ", DialogState())
