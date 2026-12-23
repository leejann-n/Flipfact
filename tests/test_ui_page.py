"""Streamlit 화면 테스트(AppTest, 브라우저 없음). 가짜 LLM·가짜 OCR만 쓰고 실제 호출은 없다."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from fakes_agent import GOOD, TEXT, make_deps, make_retriever, supported
from flipfact.api.main import Runtime
from flipfact.clients.llm import FakeLLM
from flipfact.service.factory import make_service_factory
from flipfact.service.guarded import GuardedAnalysis
from flipfact.service.ingredients import DataInfo
from flipfact.service.limits import KST, UsageLimiter, UsageLimits

HAIKU = "claude-haiku-5-5"
INFO = DataInfo(
    snapshot="20261215",
    notice_no="식품의약품안전처고시 제2026-19호",
    effective_date="2026-03-18",
    ingredients=21998,
)
EMPTY = "고시 별표 1·2에 해당하는 성분을 찾지 못했습니다. 안전하다는 뜻은 아닙니다."


def priced(llm: FakeLLM) -> FakeLLM:
    llm.model = HAIKU
    return llm


def make_runtime(
    tmp_path: Path,
    *,
    info: DataInfo | None = INFO,
    llm: bool = True,
    limits: UsageLimits | None = None,
) -> Runtime:
    base = make_deps(make_retriever(tmp_path), None)
    factory = make_service_factory(
        base,
        llm_builder=(lambda: priced(FakeLLM([GOOD] * 3))) if llm else None,
        judge_builder=(lambda: priced(FakeLLM([supported(0, 1)] * 3))) if llm else None,
    )
    limiter = UsageLimiter(limits, now=lambda: datetime(2026, 12, 21, 12, tzinfo=KST))
    return Runtime(
        analysis=GuardedAnalysis(limiter, factory),
        limiter=limiter,
        ingredients=None,  # type: ignore[arg-type]
        data_info=info,
        llm_enabled=llm,
        photo_enabled=False,
    )


def script(runtime):  # type: ignore[no-untyped-def]  # AppTest가 소스만 떼어 실행하므로 표기를 쓰지 않는다
    from flipfact.ui.page import run

    run(runtime)


def script_without_runtime():  # type: ignore[no-untyped-def]
    from flipfact.ui.page import run

    run()


def start(runtime: Runtime) -> AppTest:
    at = AppTest.from_function(script, kwargs={"runtime": runtime}, default_timeout=30)
    return at.run()


def texts(elements) -> list[str]:  # type: ignore[no-untyped-def]
    return [e.value for e in elements]


def chips(body: str) -> dict[str, int]:
    """요약 숫자 칩(라벨 → 성분 수). 화면의 요약은 한 줄 문장이 아니라 작은 상자들이다."""
    found = re.findall(
        r'class="ff-count-label">([^<]*)</span><span class="ff-count-num ff-num">(\d+)</span>', body
    )
    return {label: int(n) for label, n in found}


def position(at: AppTest, needle: str) -> int:
    """화면에 그려진 순서(위→아래)에서 needle이 들어 있는 첫 요소의 위치."""
    flat = [str(getattr(e, "value", None) or getattr(e, "label", "")) for e in at.main]
    for index, text in enumerate(flat):
        # 태그를 뗀 글자로도 찾는다(숫자를 고정폭 span으로 감싸도 문장은 같다)
        if needle in text or needle in re.sub(r"<[^>]+>", "", text):
            return index
    raise AssertionError(f"{needle!r}이 화면에 없다")


@pytest.fixture
def runtime(tmp_path: Path) -> Runtime:
    return make_runtime(tmp_path)


# --- 머리·소개 ---


def test_header_has_the_one_line_intro_and_the_five_steps(runtime: Runtime) -> None:
    at = start(runtime)

    assert not at.exception
    body = " ".join(texts(at.markdown) + texts(at.caption))
    assert "판정은 식약처 고시 규칙이, 설명은 AI가 합니다." in body
    assert "성분 읽기 → 규정 대조 → 근거 검색 → AI 설명 → 검증" in body


def test_footer_shows_disclaimer_and_the_data_date(runtime: Runtime) -> None:
    body = " ".join(texts(start(runtime).caption))

    assert "의학적 진단이 아닙니다" in body
    assert "데이터 기준일 `20261215`" in body and "제2026-19호" in body


# --- 예시 보기 ---


def test_demo_tab_is_the_default_and_marks_the_list_as_fictional(runtime: Runtime) -> None:
    at = start(runtime)

    assert [t.label for t in at.tabs] == ["예시 보기", "직접 분석"]
    body = " ".join(texts(at.markdown))
    assert "예시용 가상 목록" in body and "실제 제품이 아닙니다" in body
    assert at.radio(key="demo_choice").options  # 예시 3개를 고를 수 있다


def test_demo_report_shows_summary_then_cards_before_the_ai_explanation(runtime: Runtime) -> None:
    at = start(runtime)

    summary = position(at, "성분 8개 · 사용한도 2개 · 조건부 금지 1개")
    cards = position(at, "판정 카드")
    first_card = position(at, 'id="demo-card-0"')
    ai = position(at, "AI 설명 8문장")
    assert summary < cards < first_card < ai  # 판정 카드가 AI 설명보다 먼저다


def test_the_ai_explanation_is_collapsed_and_titled_with_its_status(runtime: Runtime) -> None:
    at = start(runtime)

    explanation = next(e for e in at.expander if e.label.startswith("AI 설명"))
    assert explanation.label == "AI 설명 8문장 · 모두 근거 연결 · 검증 통과"
    assert explanation.proto.expanded is False


def test_switching_examples_shows_transparency_and_review_counts(runtime: Runtime) -> None:
    at = start(runtime)

    at.radio(key="demo_choice").set_value("transparency").run()
    body = " ".join(texts(at.markdown))
    assert "폴리소베이트" in body and "후보: 판테놀" in body
    assert "적색102호" in body and "소르빅애씨드" in body
    assert chips(body)["규정 해당 없음"] == 5 and chips(body)["검사 못함"] == 3  # 요약 칩
    # 규정 해당 없음: 개수와 함께 성분 이름을 보여 준다
    assert "규정 해당 없음 5개" in body
    assert "정제수, 부틸렌글라이콜, 병풀추출물, 시트릭애씨드, 향료" in body

    at.radio(key="demo_choice").set_value("profile").run()
    labels = [e.label for e in at.expander]
    assert "AI 설명 5문장 · 모두 근거 연결 · 검증 통과 · 확인 필요 2건" in labels
    assert any(label.startswith("확인 필요·한계") for label in labels)


def test_a_stale_example_warns_when_the_data_date_differs(tmp_path: Path) -> None:
    newer = INFO.model_copy(update={"snapshot": "20270101"})
    at = start(make_runtime(tmp_path, info=newer))

    warnings = texts(at.warning)
    assert any("20261215" in w and "20270101" in w for w in warnings)
    assert not texts(start(make_runtime(tmp_path)).warning)  # 같으면 경고가 없다


# --- 직접 분석 ---


def run_live(at: AppTest, text: str, **inputs) -> AppTest:  # type: ignore[no-untyped-def]
    at.text_area(key="live_text").set_value(text)
    if inputs.get("pregnant"):
        at.checkbox(key="live_pregnant").check()
    if inputs.get("allergies"):
        at.text_input(key="live_allergies").set_value(inputs["allergies"])
    return at.button(key="live_run").click().run()


def test_live_analysis_shows_cards_before_the_collapsed_explanation(runtime: Runtime) -> None:
    at = run_live(start(runtime), TEXT)

    assert not at.exception
    labels = [e.label for e in at.expander]
    assert "AI 설명 2문장 · 모두 근거 연결 · 검증 통과" in labels
    assert position(at, 'id="live-card-0"') < position(at, "AI 설명 2문장")


def test_empty_cards_show_the_fixed_message(runtime: Runtime) -> None:
    at = run_live(start(runtime), "정제수, 글리세린")

    assert EMPTY in texts(at.info)
    assert not any(e.label.startswith("AI 설명 2문장") for e in at.expander)


def test_profile_input_is_reflected_in_the_report(runtime: Runtime) -> None:
    at = run_live(start(runtime), TEXT, pregnant=True, allergies="메탄올, 땅콩오일")

    body = " ".join(texts(at.markdown))
    assert "내가 표시한 정보" in " ".join(texts(at.subheader))
    assert "임신·수유 중 사용 가능 여부는 이 분석으로 판단할 수 없습니다" in body
    assert "'메탄올'이(가) 성분표에 있습니다" in body and "'땅콩오일'" in body


def test_the_allergy_scope_sentence_is_on_the_screen(runtime: Runtime) -> None:
    body = " ".join(texts(start(runtime).caption))

    assert "별칭·영문명" in body and "향료" in body
    assert "글자가 같은 것만" not in body


def test_invalid_input_shows_a_message_not_an_exception(runtime: Runtime) -> None:
    at = run_live(start(runtime), "   ")

    assert not at.exception
    assert texts(at.error)  # 입력이 비었다는 안내


def test_without_an_llm_the_screen_says_it_shows_verdicts_only(tmp_path: Path) -> None:
    at = run_live(start(make_runtime(tmp_path, llm=False)), TEXT)

    assert any("AI 설명 없이" in i for i in texts(at.info))
    assert any(e.label == "AI 설명 없음 · 판정과 근거만 제공" for e in at.expander)


def test_photo_mode_explains_when_it_is_unavailable(runtime: Runtime) -> None:
    at = start(runtime)

    at.radio(key="input_mode").set_value("사진").run()

    assert any("사진 분석을 쓸 수 없습니다" in w for w in texts(at.warning))


def test_remaining_usage_is_shown_and_decreases(runtime: Runtime) -> None:
    at = start(runtime)
    before = " ".join(texts(at.caption))
    at = run_live(at, TEXT)
    after = " ".join(texts(at.caption))

    assert "오늘 남은 분석 100회" in before and "이 화면 5회" in before
    assert "오늘 남은 분석 99회" in after and "이 화면 4회" in after


# --- 불러오는 중 안내, 라벨·카드 연결 ---


def test_the_header_and_a_loading_notice_are_drawn_before_the_runtime_is_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """콜드 스타트(최대 1분) 동안 빈 화면이 아니라 머리와 안내가 보여야 한다."""

    def slow_and_broken() -> Runtime:
        raise RuntimeError("로딩 중 실패를 흉내 낸다")

    monkeypatch.setattr("flipfact.ui.page.default_runtime", slow_and_broken)
    at = AppTest.from_function(script_without_runtime, default_timeout=30).run()

    assert at.exception  # 로딩이 끝나지 않은 상태를 그대로 보여 준다
    assert any("최대 1분" in i.value for i in at.info)
    assert "판정은 식약처 고시 규칙이" in " ".join(texts(at.markdown))
    assert at.title[0].value == "Flip:primary[Fact]"  # "Fact"만 로즈


def test_the_loading_notice_disappears_once_the_runtime_is_ready(runtime: Runtime) -> None:
    at = start(runtime)

    assert not any("최대 1분" in i.value for i in at.info)


def test_label_links_point_at_cards_that_exist_on_the_page(runtime: Runtime) -> None:
    import re

    body = " ".join(texts(start(runtime).markdown))

    links = re.findall(r'class="ff-hl" href="#([^"]+)"', body)
    ids = re.findall(r'<section class="ff-card [^"]*" id="([^"]+)"', body)
    assert links and set(links) <= set(ids)


def test_card_ids_stay_unique_when_the_example_and_the_live_report_are_both_shown(
    runtime: Runtime,
) -> None:
    import re

    at = run_live(start(runtime), TEXT)

    body = " ".join(texts(at.markdown))
    ids = re.findall(r'id="((?:demo|live)-(?:card-\d+|label))"', body)
    assert len(ids) == len(set(ids)) and any(i.startswith("live-") for i in ids)
    assert any(i.startswith("demo-") for i in ids)


def test_the_example_tab_shows_the_ingredient_label_at_the_top_of_the_report(
    runtime: Runtime,
) -> None:
    at = start(runtime)

    label = position(at, 'id="demo-label"')
    assert label < position(at, "성분 8개 · 사용한도 2개") < position(at, "판정 카드")


# --- U5c: 도장 의미·용어 ----------------------------------------------------------------------


def screen_text(at: AppTest) -> str:
    """화면의 모든 마크다운·안내를 태그를 뗀 글자로 합친다."""
    parts = texts(at.markdown) + texts(at.caption) + texts(at.info) + texts(at.warning)
    return re.sub(r"<[^>]+>", "", " ".join(parts))


@pytest.mark.parametrize("example", ["basic", "transparency", "profile"])
def test_the_word_token_is_not_shown_to_users(runtime: Runtime, example: str) -> None:
    at = start(runtime)
    at.radio(key="demo_choice").set_value(example).run()

    assert "토큰" not in screen_text(at)
    assert "토큰" not in " ".join(e.label for e in at.expander)


def test_the_summary_and_the_no_rule_section_use_the_same_word_for_ingredients(
    runtime: Runtime,
) -> None:
    at = start(runtime)
    at.radio(key="demo_choice").set_value("transparency").run()

    text = screen_text(at)
    summary = chips(" ".join(texts(at.markdown)))
    assert summary["규정 해당 없음"] == 5 and summary["검사 못함"] == 3  # 요약 칩
    assert "규정 해당 없음 5개** —" in text  # 아래 구역(성분 이름 목록이 붙는다)
    assert "토큰" not in text


def test_cards_show_the_regulation_stamp_and_the_certainty_apart(runtime: Runtime) -> None:
    body = " ".join(texts(start(runtime).markdown))

    assert re.search(r'ff-stamp ff-stamp-limit">사용한도 <span class="ff-num">1.0%</span>', body)
    assert 'class="ff-stamp ff-stamp-conditional">조건부 금지</span>' in body
    assert "ff-stamp-confirmed" not in body
    assert body.count('class="ff-chip">확정</span>') >= 2  # 확실성은 카드 안의 작은 글자


def test_the_limonene_card_front_shows_the_item_name_and_condition_once(runtime: Runtime) -> None:
    text = screen_text(start(runtime))

    assert "별표 1 · 과산화물가가 20mmol/L을 초과하는 d-리모넨" in text
    assert "금지 · 별표 1 · 금지 · 별표 1" not in text


def test_the_focus_list_is_the_compact_block_not_a_big_markdown_list(runtime: Runtime) -> None:
    body = " ".join(texts(start(runtime).markdown))

    assert 'class="ff-focus"' in body and 'class="ff-focus-list"' in body
    assert "**이 예시가 보여 주는 것**" not in body
