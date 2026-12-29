"""성분표 두 개 비교의 테스트. 판정은 기존 분석 서비스가 하고 여기서는 집합 연산만 본다."""

from pathlib import Path

from fakes_agent import FakeNormalizer, make_deps, make_retriever
from flipfact.normalize.models import MatchResult
from flipfact.service.analysis import PREGNANCY_NOTE, AnalysisService
from flipfact.service.compare import NOT_COMPARED_NOTE, compare_labels
from flipfact.service.models import Profile


class Normalizer(FakeNormalizer):
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        ids = {"글리세린": "i2", "Glycerin": "i2", "부틸렌글라이콜": "i3"}
        if raw in ids:
            return MatchResult(raw=raw, ingredient_id=ids[raw], stage="exact", score=1.0)
        if raw == "글리세린류":
            return MatchResult(
                raw=raw, ingredient_id="i2", stage="fuzzy", score=0.8, is_uncertain=True
            )
        return super().match(raw, alternatives)


def service(tmp_path: Path) -> AnalysisService:
    deps = make_deps(make_retriever(tmp_path), None)
    deps.normalizer = Normalizer()
    return AnalysisService(deps)


def names(items) -> list[str]:  # type: ignore[no-untyped-def]
    return [i.name for i in items]


def test_common_and_one_sided_ingredients_are_separated(tmp_path: Path) -> None:
    result = compare_labels(service(tmp_path), "글리세린, 페녹시에탄올", "Glycerin, 부틸렌글라이콜")
    assert names(result.common) == ["글리세린"]
    assert names(result.only_a) == ["페녹시에탄올"]
    assert names(result.only_b) == ["부틸렌글라이콜"]


def test_unidentified_or_uncertain_names_are_not_called_one_sided(tmp_path: Path) -> None:
    result = compare_labels(service(tmp_path), "글리세린, 모르는성분", "글리세린류")
    assert result.uncompared_a == ["모르는성분"]
    assert result.uncompared_b == ["글리세린류"]
    assert "모르는성분" not in names(result.only_a)
    assert NOT_COMPARED_NOTE in result.notes


def test_each_side_keeps_the_rule_check_of_the_analysis_service(tmp_path: Path) -> None:
    result = compare_labels(service(tmp_path), "메탄올", "글리세린")
    assert [f.name for f in result.flagged_a] == ["메탄올"]
    assert result.flagged_a[0].violations[0].source_id == "고시 별표 1 #1"
    assert result.flagged_b == []


def test_profile_and_medical_question_use_the_same_code_as_analysis(tmp_path: Path) -> None:
    result = compare_labels(
        service(tmp_path),
        "페녹시에탄올",
        "글리세린",
        profile=Profile(pregnant_or_nursing=True, allergies=["페녹시에탄올"]),
        question="임신 중인데 어느 쪽이 나아요?",
    )
    assert result.medical_notice and "임신" in result.medical_notice
    assert result.notes.count(PREGNANCY_NOTE) == 1
    assert [a.status for a in result.allergies_a] == ["found"]
    assert result.allergies_b[0].status != "found"


def test_same_ingredient_written_twice_is_listed_once(tmp_path: Path) -> None:
    result = compare_labels(service(tmp_path), "글리세린, Glycerin", "메탄올")
    assert names(result.only_a) == ["글리세린"]
