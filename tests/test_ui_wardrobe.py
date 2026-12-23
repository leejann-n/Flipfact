""" "내 화장대" 탭 (ADR-045). AppTest는 파일 업로드를 못 하므로 불러오기는 함수로 검사한다."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from fakes_agent import TEXT
from flipfact.api.main import create_app
from flipfact.api.remote import build_remote_runtime
from flipfact.clients.flipfact_api import FlipFactApiClient
from flipfact.personalize.wardrobe import (
    Product,
    ProductType,
    Wardrobe,
    export_wardrobe,
)
from flipfact.service.models import Profile
from flipfact.ui import wardrobe_tab
from test_ui_page import make_runtime, script, texts
from test_wardrobe_service import product, service


@pytest.fixture
def runtime(tmp_path: Path):  # type: ignore[no-untyped-def]
    runtime = make_runtime(tmp_path, llm=False)
    runtime.wardrobe = service()
    return runtime


def start(runtime, wardrobe: Wardrobe | None = None) -> AppTest:  # type: ignore[no-untyped-def]
    at = AppTest.from_function(script, kwargs={"runtime": runtime}, default_timeout=30)
    if wardrobe is not None:
        at.session_state[wardrobe_tab.STATE_KEY] = wardrobe
    return at.run()


def body(at: AppTest) -> str:
    elements = (at.markdown, at.caption, at.info, at.warning, at.error, at.text, at.success)
    return " ".join(v for e in elements for v in texts(e))


AHA = Wardrobe(products=[product("a", "leave_on_skin", "글라이콜릭애씨드")])


def test_storage_and_scope_notices_always_shown(runtime) -> None:  # type: ignore[no-untyped-def]
    shown = body(start(runtime))
    assert wardrobe_tab.STORAGE_NOTICE in shown
    assert "시트릭애씨드" in shown and "아스코빌글루코사이드" in shown and "만델릭애씨드" in shown


def test_notice_shows_summary_and_source_link(runtime) -> None:  # type: ignore[no-untyped-def]
    shown = body(start(runtime, AHA))
    assert "자외선 차단제를 함께 쓰라는 주의 문구" in shown and "해당할 수 있습니다" in shown
    assert "https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000283642" in shown


def test_empty_routine_message(runtime) -> None:  # type: ignore[no-untyped-def]
    one = Wardrobe(products=[product("a", "leave_on_skin", "정제수")])
    assert (
        "확인한 규칙 7개 중 해당하는 안내가 없습니다. 다른 주의할 점이 없다는 뜻은 아닙니다."
        in body(start(runtime, one))
    )


def test_product_name_is_not_rendered_as_html(runtime) -> None:  # type: ignore[no-untyped-def]
    bad = "<img src=x onerror=a()>"
    at = start(runtime, Wardrobe(products=[product("a", "other", "정제수", name=bad)]))
    assert any(bad in t for t in texts(at.text))
    assert not any(bad in t for t in texts(at.markdown))


def test_delete_and_reaction(runtime) -> None:  # type: ignore[no-untyped-def]
    at = start(runtime, AHA)
    at.radio(key="wd_reaction_a").set_value("trouble").run()
    assert at.session_state[wardrobe_tab.STATE_KEY].products[0].reaction == "trouble"
    at.button(key="wd_delete_a").click().run()
    assert at.session_state[wardrobe_tab.STATE_KEY].products == []


def test_register_from_analysis(runtime) -> None:  # type: ignore[no-untyped-def]
    at = start(runtime)
    at.text_area(key="live_text").set_value(TEXT)
    at.button(key="live_run").click().run()
    at.text_input(key="wd_new_name").set_value("새 크림")
    at.button(key="wd_add").click().run()

    [added] = at.session_state[wardrobe_tab.STATE_KEY].products
    assert added.name == "새 크림" and added.ingredients and added.slots == ["am"]


def test_apply_import_replaces_and_restores_profile() -> None:
    incoming = Wardrobe(
        profile=Profile(pregnant_or_nursing=True, allergies=["리모넨", "리날룰"]),
        products=AHA.products,
    )
    state = {wardrobe_tab.STATE_KEY: Wardrobe(), "wd_reaction_a": "ok"}
    wardrobe_tab.apply_import(state, export_wardrobe(incoming).encode())

    assert state[wardrobe_tab.STATE_KEY].products == AHA.products
    assert state["live_pregnant"] is True and state["live_allergies"] == "리모넨, 리날룰"
    assert "wd_reaction_a" not in state  # 옛 위젯 값이 불러온 값을 덮어쓰지 않는다


@pytest.mark.parametrize("data", [b"{", None])
def test_broken_import_keeps_wardrobe(data: bytes | None) -> None:
    state = {wardrobe_tab.STATE_KEY: AHA}
    wardrobe_tab.apply_import(state, data)

    assert state[wardrobe_tab.STATE_KEY] is AHA
    assert state[wardrobe_tab.MESSAGE_KEY][0] == "error"


def test_add_rejects_over_limit_and_long_names() -> None:
    full = Wardrobe(
        products=[
            Product(id=f"x{i}", name="n", product_type=ProductType.OTHER, ingredients=[])
            for i in range(30)
        ]
    )
    with pytest.raises(ValueError, match="30개"):
        wardrobe_tab.add_product(full, "새", ProductType.OTHER, ["am"], ["정제수"])
    with pytest.raises(ValueError, match="이름"):
        wardrobe_tab.add_product(Wardrobe(), "  ", ProductType.OTHER, [], ["정제수"])
    added, skipped = wardrobe_tab.add_product(
        Wardrobe(), "새", ProductType.OTHER, [], ["a" * 101, "정제수"]
    )
    assert added.products[0].ingredients == ["정제수"] and skipped == 1


def test_tab_only_when_the_runtime_supports_it(runtime) -> None:  # type: ignore[no-untyped-def]
    assert [t.label for t in start(runtime).tabs] == ["예시 보기", "직접 분석", "내 화장대"]
    runtime.wardrobe = None
    assert [t.label for t in start(runtime).tabs] == ["예시 보기", "직접 분석"]


@pytest.mark.parametrize("supported", [True, False])
def test_http_mode_follows_the_server(runtime, supported: bool) -> None:  # type: ignore[no-untyped-def]
    if not supported:
        runtime.wardrobe = None
    client = FlipFactApiClient("http://api.test", http=TestClient(create_app(runtime)))
    assert (build_remote_runtime(client).wardrobe is not None) is supported
