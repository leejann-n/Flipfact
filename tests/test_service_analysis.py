"""분석 서비스(U1) 테스트. LLM은 FakeLLM, OCR은 가짜 엔진이다. 실제 호출 없음."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from PIL import Image

from fakes_agent import (
    GOOD,
    INCOMPLETE,
    TEXT,
    FakeNormalizer,
    FakeOcr,
    jpeg_bytes,
    make_deps,
    make_retriever,
    supported,
)
from flipfact.agent.graph import run_analysis
from flipfact.agent.render import render_report
from flipfact.clients.llm import FakeLLM
from flipfact.normalize.models import MatchResult
from flipfact.service.analysis import ALLERGY_SCOPE_NOTE, PREGNANCY_NOTE, AnalysisService
from flipfact.service.models import (
    AnalysisRequest,
    InvalidRequestError,
    Profile,
    ProgressEvent,
    ResultEvent,
)


@pytest.fixture
def retriever(tmp_path: Path):  # type: ignore[no-untyped-def]
    return make_retriever(tmp_path)


def service(retriever, llm=None, judge=None, **kw) -> AnalysisService:  # type: ignore[no-untyped-def]
    return AnalysisService(make_deps(retriever, llm, judge, **kw))


def nodes(events) -> list[str]:  # type: ignore[no-untyped-def]
    return [e.node for e in events if isinstance(e, ProgressEvent)]


# --- 같은 경로, 같은 결과 -----------------------------------------------------


def test_analyze_gives_the_same_report_as_running_the_agent_directly(retriever) -> None:  # type: ignore[no-untyped-def]
    direct = run_analysis(
        make_deps(retriever, FakeLLM([GOOD]), FakeLLM([supported(0, 1)])), TEXT, run_id="x"
    )

    report = service(retriever, FakeLLM([GOOD]), FakeLLM([supported(0, 1)])).analyze(
        AnalysisRequest(text=TEXT)
    )

    assert report.model_dump(exclude={"profile_notes"}) == direct.model_dump(
        exclude={"profile_notes"}
    )


# --- 진행 이벤트 -----------------------------------------------------------------


def test_stream_reports_each_node_then_the_result(retriever) -> None:  # type: ignore[no-untyped-def]
    svc = service(retriever, FakeLLM([GOOD]), FakeLLM([supported(0, 1)]))

    events = list(svc.stream(AnalysisRequest(text=TEXT)))

    assert nodes(events) == [
        "guard", "extract", "normalize", "check_rules", "retrieve",
        "draft_report", "verify", "finalize",
    ]  # fmt: skip
    assert isinstance(events[-1], ResultEvent) and events[-1].report.claims
    assert all(isinstance(e, ProgressEvent) for e in events[:-1])


def test_progress_events_carry_korean_labels_and_the_draft_attempt(retriever) -> None:  # type: ignore[no-untyped-def]
    svc = service(retriever, FakeLLM([INCOMPLETE, GOOD]), FakeLLM([supported(0, 1)]))

    events = [e for e in svc.stream(AnalysisRequest(text=TEXT)) if isinstance(e, ProgressEvent)]

    drafts = [e for e in events if e.node == "draft_report"]
    assert [e.attempt for e in drafts] == [1, 2]  # 검증에서 걸려 한 번 다시 썼다
    assert all(e.label for e in events)
    assert next(e for e in events if e.node == "extract").label == "성분표 읽기"


def test_deterministic_mode_never_calls_the_llm(retriever) -> None:  # type: ignore[no-untyped-def]
    llm, judge = FakeLLM([]), FakeLLM([])  # 응답이 없다: 부르면 FakeLLMExhaustedError
    svc = service(retriever, llm, judge)

    events = list(svc.stream(AnalysisRequest(text=TEXT, mode="deterministic")))

    assert "draft_report" not in nodes(events)
    assert llm.calls == [] and judge.calls == []
    result = events[-1]
    assert isinstance(result, ResultEvent)
    assert result.report.claims == [] and result.report.analysis.flagged()  # 결정적 섹션은 그대로


# --- 사진 --------------------------------------------------------------------


def test_photo_bytes_are_decoded_in_memory_and_read_by_ocr(retriever) -> None:  # type: ignore[no-untyped-def]
    ocr = FakeOcr()
    svc = service(retriever, FakeLLM([GOOD]), FakeLLM([supported(0, 1)]), ocr=ocr)

    events = list(svc.stream(AnalysisRequest(image_bytes=jpeg_bytes((40, 30)))))

    assert ocr.seen_sizes == [(40, 30)]
    assert next(e for e in events if getattr(e, "node", "") == "extract").label == (
        "사진에서 성분 읽기"
    )
    assert events[-1].report.analysis.flagged()  # type: ignore[union-attr]


def test_phone_photo_orientation_is_applied_before_reading(retriever) -> None:  # type: ignore[no-untyped-def]
    ocr = FakeOcr()
    svc = service(retriever, None, ocr=ocr)

    svc.analyze(AnalysisRequest(image_bytes=jpeg_bytes((40, 30), orientation=6)))

    assert ocr.seen_sizes == [(30, 40)]  # 가로 사진이 세로로 눕혀 저장된 경우를 바로 세운다


def test_photo_is_never_written_to_disk(retriever, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def forbidden(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("사진 처리 중 디스크에 쓰려 했다")

    payload = jpeg_bytes()  # 업로드 바이트는 금지 전에 만든다
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", forbidden)
    monkeypatch.setattr(tempfile, "mkstemp", forbidden)
    monkeypatch.setattr(tempfile, "TemporaryFile", forbidden)
    monkeypatch.setattr(Image.Image, "save", forbidden)
    svc = service(retriever, None, ocr=FakeOcr())

    report = svc.analyze(AnalysisRequest(image_bytes=payload))

    assert report.analysis.tokens


def test_service_keeps_no_reference_to_the_decoded_photo(retriever) -> None:  # type: ignore[no-untyped-def]
    import gc
    import weakref

    class KeepsWeakRef(FakeOcr):
        def read(self, image):  # type: ignore[no-untyped-def]
            self.ref = weakref.ref(image)  # 약한 참조라 사진을 붙잡지 않는다
            return super().read(image)

    ocr = KeepsWeakRef()
    svc = service(retriever, None, ocr=ocr)

    svc.analyze(AnalysisRequest(image_bytes=jpeg_bytes()))
    gc.collect()

    assert ocr.ref() is None  # 분석이 끝나면 디코딩한 사진은 어디에도 남지 않는다


# --- 잘못된 입력 ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("request_kwargs", "code"),
    [
        ({}, "no_input"),
        ({"text": TEXT, "image_bytes": b"x"}, "both_inputs"),
        ({"text": "   "}, "empty_text"),
        ({"text": "가" * 6000}, "text_too_long"),
        ({"image_bytes": b"not an image"}, "bad_image"),
        ({"image_bytes": b"\x00" * (8 * 1024 * 1024 + 1)}, "image_too_large"),
    ],
)
def test_bad_requests_raise_an_error_with_a_code(retriever, request_kwargs, code) -> None:  # type: ignore[no-untyped-def]
    svc = service(retriever, None, ocr=FakeOcr())

    with pytest.raises(InvalidRequestError) as error:
        svc.analyze(AnalysisRequest(**request_kwargs))

    assert error.value.code == code


def test_photo_without_an_ocr_engine_is_rejected(retriever) -> None:  # type: ignore[no-untyped-def]
    svc = service(retriever, None, ocr=None)

    with pytest.raises(InvalidRequestError) as error:
        svc.analyze(AnalysisRequest(image_bytes=jpeg_bytes()))

    assert error.value.code == "photo_unavailable"


def test_error_is_raised_when_the_stream_is_started_not_midway(retriever) -> None:  # type: ignore[no-untyped-def]
    svc = service(retriever, None)

    with pytest.raises(InvalidRequestError):
        svc.stream(AnalysisRequest())  # 이터레이터를 돌리기 전에 바로 실패한다


def test_too_many_or_too_long_allergies_are_rejected(retriever) -> None:  # type: ignore[no-untyped-def]
    svc = service(retriever, None)

    for allergies in (["가"] * 11, ["가" * 41]):
        with pytest.raises(InvalidRequestError) as error:
            svc.analyze(AnalysisRequest(text=TEXT, profile=Profile(allergies=allergies)))
        assert error.value.code == "bad_profile"


# --- 개인정보: 사용자 입력을 남기는 로그는 쓰지 않는다 -------------------------------------


@pytest.mark.parametrize("field", ["guard_log_path", "verify_log_path"])
def test_service_refuses_deps_that_log_user_input(retriever, tmp_path, field) -> None:  # type: ignore[no-untyped-def]
    deps = make_deps(retriever, None, **{field: tmp_path / "log.jsonl"})

    with pytest.raises(ValueError, match="로그"):
        AnalysisService(deps)


# --- 프로필: 임신·수유, 알레르기 --------------------------------------------------------


def test_pregnancy_flag_adds_a_notice_without_skipping_the_explanation(retriever) -> None:  # type: ignore[no-untyped-def]
    llm = FakeLLM([GOOD])
    svc = service(retriever, llm, FakeLLM([supported(0, 1)]))

    report = svc.analyze(AnalysisRequest(text=TEXT, profile=Profile(pregnant_or_nursing=True)))

    assert any("임신·수유" in n for n in report.profile_notes)
    assert report.guard.medical is False  # 질문이 아니라 프로필이므로 설명은 그대로 쓴다
    assert len(llm.calls) == 1 and report.claims


class AliasNormalizer(FakeNormalizer):
    """영문 별칭과 성분표에 없는 성분을 아는 가짜 정규화기."""

    EXTRA = {"Phenoxyethanol": "i1", "Glycerin": "i7"}

    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        if raw in self.EXTRA:
            return MatchResult(raw=raw, ingredient_id=self.EXTRA[raw], stage="exact", score=1.0)
        return super().match(raw, alternatives)


def alias_service(retriever, **kw) -> AnalysisService:  # type: ignore[no-untyped-def]
    deps = make_deps(retriever, None, **kw)
    deps.normalizer = AliasNormalizer()
    return AnalysisService(deps)


def allergy_notes(svc: AnalysisService, text: str, *names: str) -> list[str]:
    report = svc.analyze(AnalysisRequest(text=text, profile=Profile(allergies=list(names))))
    return report.profile_notes


def test_allergy_with_the_same_letters_is_found_without_the_normalizer(retriever) -> None:  # type: ignore[no-untyped-def]
    notes = allergy_notes(
        service(retriever, None), "정제수, 세틸알코올, 페녹시에탄올", "페녹시에탄올"
    )

    assert "내가 표시한 '페녹시에탄올'이(가) 성분표에 있습니다." in notes


def test_allergy_written_as_an_english_name_is_found_as_the_same_ingredient(retriever) -> None:  # type: ignore[no-untyped-def]
    notes = allergy_notes(alias_service(retriever), TEXT, "Phenoxyethanol")

    assert (
        "내가 표시한 'Phenoxyethanol'은(는) 성분표의 '페녹시에탄올'와(과) 같은 성분입니다." in notes
    )


def test_a_name_that_is_not_an_ingredient_is_never_reported_as_absent(retriever) -> None:  # type: ignore[no-untyped-def]
    notes = allergy_notes(service(retriever, None), "정제수, 세틸알코올, 페녹시에탄올", "알코올")

    note = next(n for n in notes if "'알코올'" in n)
    assert "성분으로 확인하지 못했습니다" in note and "직접 확인하세요" in note
    assert "확인되지 않았습니다" not in note and "세틸" not in note  # 부분 일치로 걸지 않는다


def test_a_known_ingredient_missing_from_the_label_says_none_with_the_unidentified_count(
    retriever,
) -> None:  # type: ignore[no-untyped-def]
    notes = allergy_notes(alias_service(retriever), TEXT, "Glycerin")

    note = next(n for n in notes if "'Glycerin'" in n)
    assert "같은 성분으로 확인되지 않았습니다" in note
    assert "성분으로 확인하지 못한 항목이 1개" in note  # 정제수는 가짜 정규화기가 모른다


def test_the_same_ingredient_check_comes_from_the_deps(retriever) -> None:  # type: ignore[no-untyped-def]
    """같은 CAS 같은 성분 판정은 의존성으로 받는다(운영은 DB의 CAS, 테스트는 id 비교만)."""
    deps = make_deps(retriever, None, same_ingredient=lambda a, b: {a, b} == {"i1", "i7"})
    deps.normalizer = AliasNormalizer()

    notes = allergy_notes(AnalysisService(deps), TEXT, "Glycerin")

    assert any("'Glycerin'은(는) 성분표의 '페녹시에탄올'와(과) 같은 성분입니다" in n for n in notes)


def test_empty_profile_adds_nothing(retriever) -> None:  # type: ignore[no-untyped-def]
    assert service(retriever, None).analyze(AnalysisRequest(text=TEXT)).profile_notes == []


def test_rendered_report_shows_profile_notes(retriever) -> None:  # type: ignore[no-untyped-def]
    report = service(retriever, None).analyze(
        AnalysisRequest(text=TEXT, profile=Profile(pregnant_or_nursing=True))
    )

    assert "임신·수유" in render_report(report)


def test_allergy_notes_state_the_scope_of_the_match(retriever) -> None:  # type: ignore[no-untyped-def]
    svc = service(retriever, None)

    report = svc.analyze(AnalysisRequest(text=TEXT, profile=Profile(allergies=["페녹시에탄올"])))

    scope = [n for n in report.profile_notes if n == ALLERGY_SCOPE_NOTE]
    assert len(scope) == 1  # 알레르기가 여럿이어도 범위 안내는 한 번
    assert "별칭" in scope[0] and "영문명" in scope[0] and "향료" in scope[0]
    assert "글자가 같은 것만" not in scope[0]  # 예전 범위(글자 비교만)를 더는 말하지 않는다


def test_the_pregnancy_note_is_polite(retriever) -> None:  # type: ignore[no-untyped-def]
    notes = (
        service(retriever, None)
        .analyze(AnalysisRequest(text=TEXT, profile=Profile(pregnant_or_nursing=True)))
        .profile_notes
    )

    assert notes == [PREGNANCY_NOTE] and PREGNANCY_NOTE.endswith("상의하세요.")


def test_no_scope_note_without_allergies(retriever) -> None:  # type: ignore[no-untyped-def]
    report = service(retriever, None).analyze(
        AnalysisRequest(text=TEXT, profile=Profile(pregnant_or_nursing=True))
    )

    assert ALLERGY_SCOPE_NOTE not in report.profile_notes
