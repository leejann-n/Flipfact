"""후속 질문에 근거를 보여주는 Q&A의 테스트. LLM을 쓰지 않는다."""

from pathlib import Path

import pytest

from fakes_agent import RULES, TEXT, FakeNormalizer, _rule, make_deps, make_retriever
from flipfact.analyze import NO_EVIDENCE
from flipfact.normalize.models import MatchResult
from flipfact.regulation.checker import RuleChecker
from flipfact.service.analysis import AnalysisService
from flipfact.service.models import AnalysisRequest, InvalidRequestError
from flipfact.service.qa import ASK_WHICH, DialogState, _pick, answer_question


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


class WiderNormalizer(FakeNormalizer):
    """규정에 없는 성분(글리세린)도 사전에 있는 정규화기."""

    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        if raw == "글리세린":
            return MatchResult(raw=raw, ingredient_id="i2", stage="exact", score=1.0)
        return super().match(raw, alternatives)


@pytest.fixture
def wide(tmp_path: Path) -> AnalysisService:
    """사전에는 없고 별표에만 있는 금지 성분이 있는 서비스. 실제 별표 1이 대부분 그렇다."""
    deps = make_deps(make_retriever(tmp_path), None)
    deps.normalizer = WiderNormalizer()
    extra = [_rule("a1-2", 1, 2, "하이드로퀴논"), _rule("a1-3", 1, 3, "1,4-다이옥산")]
    deps.checker = RuleChecker(RULES + extra, master_names={"i1": "페녹시에탄올", "i9": "메탄올"})
    return AnalysisService(deps)


def names(answer) -> list[str]:  # type: ignore[no-untyped-def]
    return [i.name for i in answer.ingredients]


def test_a_name_inside_a_longer_name_is_not_the_answer(wide) -> None:  # type: ignore[no-untyped-def]
    state = analysed(wide, "글리세린, 메탄올")

    answer = answer_question(
        wide, "니트로글리세린 써도 되나요", state, mentioned=["니트로글리세린"]
    )

    assert names(answer) == []
    assert answer.unresolved == ["니트로글리세린"]
    assert "안전하다는 뜻은 아닙니다" in answer.message


def test_a_banned_name_is_not_dropped_next_to_an_analysed_one(wide) -> None:  # type: ignore[no-untyped-def]
    state = analysed(wide, "글리세린, 정제수")

    answer = answer_question(wide, "글리세린이랑 하이드로퀴논 중 금지된 성분은?", state)

    assert set(names(answer)) == {"글리세린", "하이드로퀴논"}


@pytest.mark.parametrize("name", ["하이드로퀴논", "1,4-다이옥산"])
def test_a_banned_name_outside_the_dictionary_is_found(wide, name: str) -> None:  # type: ignore[no-untyped-def]
    answer = answer_question(wide, f"{name}은 써도 돼?", DialogState())

    assert names(answer) == [name]
    assert answer.ingredients[0].violations


def test_no_rule_hit_is_never_presented_as_confirmed_safe(wide) -> None:  # type: ignore[no-untyped-def]
    answer = answer_question(wide, "글리세린 금지 성분이야?", DialogState())

    (item,) = answer.ingredients
    assert "찾지 못했습니다" in item.rule_note and "안전하다는 뜻은 아닙니다" in item.rule_note
    assert "확인한 내용" not in answer.message


def test_a_particle_is_not_shown_as_part_of_a_banned_name() -> None:
    """실제 데이터에서는 조사가 붙은 낱말도 계열 규칙에 걸려, 둘 다 후보가 된다."""
    bare, joined = object(), object()

    assert _pick([("성분는", False), ("성분", False)], {"성분는": joined, "성분": bare}) is bare
    assert _pick([("카카오", True), ("카카", False)], {"카카오": joined, "카카": bare}) is joined
