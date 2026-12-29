"""비교·회수 조회·물어보기 탭 (AppTest). 가짜 LLM만 쓴다."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from fakes_agent import TEXT, make_deps, make_retriever
from flipfact.api.remote import build_remote_runtime
from flipfact.clients.flipfact_api import FlipFactApiClient
from flipfact.service.analysis import AnalysisService
from flipfact.service.ask import ASK_MEDICAL_NOTICE, FALLBACK_NOTICE, AskService
from flipfact.service.compare import CompareService
from flipfact.service.recall import RecallLookup
from test_api_ask import with_features
from test_service_ask import Llm, record
from test_ui_page import make_runtime, start, texts


def runtime_with(tmp_path: Path, responses=None, *, records=None):  # type: ignore[no-untyped-def]
    runtime = make_runtime(tmp_path, llm=responses is not None)
    service = AnalysisService(make_deps(make_retriever(tmp_path), None))
    recalls = RecallLookup(
        [record("가상 크림"), record("가상 토너", open_end="20260101")]
        if records is None
        else records,
        "20261201",
        today=lambda: date(2026, 12, 21),
    )
    runtime.ask = AskService(
        service,
        recalls,
        runtime.limiter,
        llm_builder=(lambda: Llm(responses)) if responses is not None else None,
    )
    runtime.compare = CompareService(service)
    runtime.recalls = recalls
    return runtime


def body(at: AppTest) -> str:
    elements = [at.markdown, at.caption, at.info, at.warning, at.error, at.text]
    return " ".join(t for group in elements for t in texts(group))


def ask(at: AppTest, question: str) -> AppTest:
    at.text_input(key="ask_question").set_value(question)
    return at.button(key="ask_run").click().run()


def test_the_new_tabs_appear_only_when_the_runtime_has_them(tmp_path: Path) -> None:
    plain = [t.label for t in start(make_runtime(tmp_path)).tabs]
    full = [t.label for t in start(runtime_with(tmp_path)).tabs]

    assert plain == ["예시 보기", "직접 분석"]
    assert full == ["예시 보기", "직접 분석", "비교", "회수 조회", "물어보기"]


def test_every_answer_shows_a_medical_notice(tmp_path: Path) -> None:
    at = start(runtime_with(tmp_path, [{"intent": "compare"}]))

    at = ask(at, "뭐가 달라")

    assert ASK_MEDICAL_NOTICE in texts(at.warning) and FALLBACK_NOTICE not in body(at)
    assert "'비교' 탭" in body(at)


def test_a_guarded_question_shows_the_fixed_guard_notice(tmp_path: Path) -> None:
    at = ask(start(runtime_with(tmp_path, [{"intent": "unsupported"}])), "임신 중인데 괜찮아")

    assert any("임신·수유 중 사용 가능 여부" in w for w in texts(at.warning))
    assert ASK_MEDICAL_NOTICE not in texts(at.warning)


def test_without_a_key_the_tab_says_accuracy_is_lower(tmp_path: Path) -> None:
    at = start(runtime_with(tmp_path))
    assert "Anthropic API로 전송" not in body(at)

    at = ask(at, "두 제품 비교해 줘")

    assert FALLBACK_NOTICE in body(at) and ASK_MEDICAL_NOTICE in texts(at.warning)


def test_with_a_key_the_tab_says_where_the_question_goes(tmp_path: Path) -> None:
    assert "Anthropic API로 전송" in body(start(runtime_with(tmp_path, [])))


def test_the_recall_tab_states_the_scope_before_and_after_a_search(tmp_path: Path) -> None:
    at = start(runtime_with(tmp_path))
    for needle in ["공개 기간 안의 이력만", "안전하다는 뜻이 아닙니다", "2건 중 1건"]:
        assert needle in body(at), needle

    at.text_input(key="recall_name").set_value("가상 크림")
    at = at.button(key="recall_run").click().run()

    assert "같은 이름일 수 있는 이력이 1건" in body(at) and "가상 사유" in body(at)


def test_the_recall_tab_without_data_does_not_claim_anything(tmp_path: Path) -> None:
    at = start(runtime_with(tmp_path, records=[]))

    assert "데이터가 없어 조회할 수 없습니다" in body(at)
    assert not any(b.key == "recall_run" for b in at.button)


def test_compare_shows_both_sides(tmp_path: Path) -> None:
    at = start(runtime_with(tmp_path))
    at.text_area(key="cmp_a").set_value(TEXT)
    at.text_area(key="cmp_b").set_value("정제수, 메탄올")

    at = at.button(key="cmp_run").click().run()

    shown = body(at)
    assert "첫 번째에만 있는 성분 1개" in shown and "페녹시에탄올" in shown
    assert "안전하다는 뜻은 아닙니다" in shown


def test_a_question_can_refer_to_the_analysis_above(tmp_path: Path) -> None:
    at = start(runtime_with(tmp_path))
    at.text_area(key="live_text").set_value(TEXT)
    at = at.button(key="live_run").click().run()

    at = ask(at, "페녹시에탄올 한도가 뭐야")
    at = ask(at, "그 성분 왜 주의해")

    assert "페녹시에탄올" in body(at) and "직전 분석 성분 3개" in body(at)
    at = at.button(key="live_reset").click().run()
    assert "직전 분석 성분" not in body(at) and FALLBACK_NOTICE not in body(at)


def test_http_mode_draws_the_new_tabs_too(tmp_path: Path) -> None:
    client = with_features(tmp_path)
    remote = build_remote_runtime(FlipFactApiClient("http://api.test", http=client))

    at = ask(start(remote), "두 제품 비교해 줘")

    assert FALLBACK_NOTICE in body(at) and ASK_MEDICAL_NOTICE in texts(at.warning)


def test_a_recall_answer_shows_which_name_was_searched(tmp_path: Path) -> None:
    at = ask(start(runtime_with(tmp_path)), "임신 중인데 가상 로션 회수 이력 있어?")

    assert "조회한 이름: 임신 중인데 가상 로션" in body(at)


def test_a_rule_line_does_not_repeat_the_same_wording() -> None:
    from flipfact.regulation.models import Violation
    from flipfact.ui.ask_tabs import violation_line

    wording = "메탄올(변성제로서만 5%까지 사용)"
    line = violation_line(
        Violation(
            type="prohibited",
            status="confirmed",
            conditional=True,
            matched_by="name",
            matched_detail="name(exact)",
            rule_id="a1-1",
            rule_name=wording,
            condition_text=wording,
            source_id="고시 별표 1 #277",
            law_name="규정",
            notice_no="n",
            effective_date="2026-03-18",
            annex=1,
            category="",
        )
    )

    assert line == f"조건부 금지 · {wording} (고시 별표 1 #277)"


@pytest.mark.parametrize(
    ("kind", "status", "expected"),
    [
        ("prohibited", "confirmed", "금지 · 이름 (s)"),
        ("restricted", "confirmed", "사용한도 · 이름 / 1.0% (s)"),
        ("restricted", "possible", "해당 가능성(확정 아님) · 사용한도 · 이름 / 1.0% (s)"),
    ],
)
def test_a_rule_line_names_the_kind_of_rule(kind: str, status: str, expected: str) -> None:
    from flipfact.regulation.models import Violation
    from flipfact.ui.ask_tabs import violation_line

    violation = Violation(
        type=kind,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        matched_by="name",
        matched_detail="d",
        rule_id="r",
        rule_name="이름",
        limit_raw="1.0%" if kind == "restricted" else None,
        source_id="s",
        law_name="l",
        notice_no="n",
        effective_date="2026-03-18",
        annex=1,
        category="",
    )

    assert violation_line(violation) == expected


def test_the_sending_notice_mentions_the_analysed_ingredients() -> None:
    from flipfact.ui.ask_tabs import ASK_SENDS

    assert "성분 이름" in ASK_SENDS and "Anthropic" in ASK_SENDS
