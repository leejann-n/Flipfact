# ruff: noqa: E501  (한국어 화면 문구 줄 길이)
"""Streamlit 화면. 그리기만 하고 판단은 하지 않는다(리포트 정리는 `view.py`, 분석은 서비스).

Streamlit은 위젯을 건드릴 때마다 이 스크립트를 처음부터 다시 실행한다. 그래서
- 무거운 객체(임베딩 모델·한도 카운터가 든 런타임)는 `st.cache_resource`로 프로세스당 한 번만 만들고,
- 사용자별 상태(세션 id, 마지막 결과)는 `st.session_state`에 둔다. 새로고침하면 세션이 새로 생긴다.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Protocol

import streamlit as st

from flipfact import config
from flipfact.api.remote import build_remote_runtime
from flipfact.clients.flipfact_api import ApiUnavailableError, FlipFactApiClient
from flipfact.demo.examples import data_mismatch, load_examples
from flipfact.demo.models import DemoExample
from flipfact.normalize.parser import split_names
from flipfact.service.analysis import ALLERGY_SCOPE_NOTE
from flipfact.service.ingredients import DataInfo
from flipfact.service.limits import DEGRADE_MESSAGES, LimitExceededError
from flipfact.service.models import (
    AnalysisRequest,
    InvalidRequestError,
    Profile,
    ProgressEvent,
    ResultEvent,
)
from flipfact.ui import ask_tabs, wardrobe_tab
from flipfact.ui import html as ui_html
from flipfact.ui.theme import build_css
from flipfact.ui.view import ReportView, build_report_view

DEMO_DIR = Path(__file__).resolve().parents[3] / config.DEMO_DIR / "examples"
TAGLINE = "판정은 식약처 고시 규칙이, 설명은 AI가 합니다."
STEPS = ("성분 읽기", "규정 대조", "근거 검색", "AI 설명", "검증")
PHOTO_NOTICE = (
    "사진은 서버에 저장하지 않고 분석 뒤 버립니다. 다만 글자를 읽으려고 Anthropic API로 전송됩니다."
)
ALLERGY_HELP = "성분 하나의 이름을 쉼표로 구분해 적어 주세요. 별칭·영문명으로 적어도 됩니다."
LOADING_MESSAGE = (
    "데이터와 모델을 불러오는 중입니다 (최대 2분). 앱을 처음 열었거나 한동안 쓰지 않았을 때만 걸리고, "
    "이 안내가 사라지면 쓸 수 있습니다."
)
SERVER_DOWN_MESSAGE = (
    "분석 서버에 연결하지 못했습니다. 서버가 켜져 있는지 확인한 뒤 화면을 새로고침해 주세요."
)
BAD_API_URL_MESSAGE = (
    "FLIPFACT_API_URL 설정이 올바르지 않습니다. http:// 또는 https:// 주소여야 합니다."
)
USAGE_UNKNOWN_MESSAGE = "남은 횟수를 불러오지 못했습니다."
RESULT_KEY = "live_result"
# "새로 입력"을 누를 때마다 올린다. 파일 업로더는 값을 비울 수 없어 키를 바꿔 새로 만든다
RESET_KEY = "live_reset_count"


class UiRuntime(Protocol):
    """화면이 아는 것: 분석, 남은 횟수, 기능 여부, 데이터 기준일.

    서비스를 직접 부르는 `Runtime`(같은 프로세스)과 HTTP로 부르는 `RemoteRuntime`이 모두 맞는다.
    """

    analysis: _Analyzer
    limiter: _UsageReader
    data_info: DataInfo | None
    llm_enabled: bool
    photo_enabled: bool


class _Analyzer(Protocol):
    def stream(
        self, request: AnalysisRequest, session_id: str | None
    ) -> Iterator[ProgressEvent | ResultEvent]: ...


class _UsageReader(Protocol):
    def usage(self, session_id: str | None): ...  # type: ignore[no-untyped-def]  # Usage·UsageOut


def _api_url() -> str | None:
    return config.get_settings().api_url


def create_runtime() -> UiRuntime:
    """`FLIPFACT_API_URL`이 있으면 HTTP로 API를 부르고, 없으면 같은 프로세스에서 서비스를 부른다."""
    url = _api_url()
    if url:
        return build_remote_runtime(FlipFactApiClient(url))  # type: ignore[return-value]
    from flipfact.api.runtime import build_runtime

    return build_runtime()  # type: ignore[return-value]


@st.cache_resource(show_spinner=False)  # 안내는 `_load_runtime`이 머리 아래에 직접 그린다
def default_runtime() -> UiRuntime:
    import os

    from flipfact.ui.secrets import export_secrets_to_env

    try:
        secrets = dict(st.secrets)
    except Exception:  # secrets 파일이 없는 로컬 실행
        secrets = {}
    if export_secrets_to_env(secrets, os.environ):
        config.get_settings.cache_clear()  # 옮긴 값이 설정에 반영되게 한다
    return create_runtime()


@st.cache_data
def demo_examples() -> list[DemoExample]:
    return load_examples(DEMO_DIR)


def run(runtime: UiRuntime | None = None) -> None:
    """페이지 전체. 테스트는 가짜 런타임을 넣고, 실행은 환경 설정으로 만든 런타임을 쓴다."""
    st.set_page_config(page_title="FlipFact")
    st.html(f"<style>{build_css()}</style>")
    _header()
    runtime = runtime or _load_runtime()
    compare = getattr(runtime, "compare", None)
    recalls = getattr(runtime, "recalls", None)
    ask = getattr(runtime, "ask", None)
    wardrobe = getattr(runtime, "wardrobe", None)
    optional = [
        ("비교", compare),
        ("회수 조회", recalls),
        ("물어보기", ask),
        ("내 화장대", wardrobe),
    ]
    names = ["예시 보기", "직접 분석"] + [name for name, part in optional if part is not None]
    tabs = dict(zip(names, st.tabs(names), strict=True))
    with tabs["예시 보기"]:
        _demo_tab(runtime.data_info)
    with tabs["직접 분석"]:
        _live_tab(runtime)
    if compare is not None:
        with tabs["비교"]:
            ask_tabs.render_compare(compare)
    if recalls is not None:
        with tabs["회수 조회"]:
            ask_tabs.render_recalls(recalls)
    if ask is not None:
        with tabs["물어보기"]:
            ask_tabs.render_ask(ask, runtime.llm_enabled, _analyzed_names())
    if wardrobe is not None:
        with tabs["내 화장대"]:
            wardrobe_tab.render(wardrobe)
    _footer(runtime.data_info)


def _load_runtime() -> UiRuntime:
    """머리를 먼저 그린 뒤 그 아래에 불러오는 중이라는 안내를 보이고, 끝나면 지운다.

    첫 실행(또는 앱이 잠들었다 깬 뒤)에는 데이터 번들 검증과 모델 로딩에 최대 2분 가까이 걸린다.
    """
    notice = st.empty()
    notice.info(LOADING_MESSAGE)
    try:
        runtime = default_runtime()
    except ApiUnavailableError:  # HTTP 모드에서 API가 꺼져 있다. 다시 시도하려면 새로고침
        notice.empty()
        st.error(SERVER_DOWN_MESSAGE)
        st.stop()
    except ValueError as error:  # 주소 형식 오류. 값은 화면에 싣지 않는다
        notice.empty()
        st.error(BAD_API_URL_MESSAGE if "FLIPFACT_API_URL" in str(error) else str(error))
        st.stop()
    notice.empty()
    return runtime


# --- 머리·하단 --------------------------------------------------------------------------------


def _header() -> None:
    with st.container(key="ff-intro"):  # 옅은 핑크 띠(style.css의 .st-key-ff-intro)
        st.title("Flip:primary[Fact]")  # "Flip"은 본문색, "Fact"만 로즈(테마의 primaryColor)
        st.caption("Flip it. Get the facts. 화장품 성분표를 공식 자료를 근거로 설명합니다.")
        st.markdown(f"**{TAGLINE}**")
        st.caption(" → ".join(STEPS))


def _footer(info: DataInfo | None) -> None:
    st.divider()
    st.caption(
        "이 분석은 공식 자료(식품의약품안전처 고시, 원료성분정보)에 근거한 정보이며 의학적 진단이 "
        "아닙니다. 피부 질환이나 임신·수유와 관련된 판단은 의사·약사 등 전문가와 상의하세요."
    )
    if info is not None:
        st.caption(
            f"데이터 기준일 `{info.snapshot}` · {info.notice_no}(시행 `{info.effective_date}`) · "
            "출처: 식품의약품안전처 화장품 원료성분정보(공공데이터포털), "
            "「화장품 안전기준 등에 관한 규정」 별표"
        )


# --- 예시 보기 ----------------------------------------------------------------------------------


def _demo_tab(info: DataInfo | None) -> None:
    examples = demo_examples()
    if not examples:
        st.info("예시가 없습니다.")
        return
    by_id = {e.id: e for e in examples}
    with st.container(key="ff-panel-demo"):  # 회색 패널: 예시 고르기와 그 안내
        chosen = st.radio(
            "예시 고르기",
            [e.id for e in examples],
            format_func=lambda i: by_id[i].title,
            key="demo_choice",
        )
        example = by_id[chosen]
        st.markdown(
            f'<span class="ff-tag">{example.label}</span> 직접 구성한 가상 목록이며 실제 제품이 아닙니다.',
            unsafe_allow_html=True,
        )
        st.markdown(ui_html.focus_html(example.focus), unsafe_allow_html=True)
        mismatch = data_mismatch(example, info)
        if mismatch:
            st.warning(mismatch)
        profile = example.request.profile
        if profile.pregnant_or_nursing or profile.allergies:
            shown = ["임신·수유 중" if profile.pregnant_or_nursing else ""]
            shown.append(
                "알레르기 표시: " + ", ".join(profile.allergies) if profile.allergies else ""
            )
            st.caption("프로필: " + " · ".join(s for s in shown if s))
    render_report(build_report_view(example.report), "demo")
    g = example.generation
    with st.expander("이 예시는 어떻게 만들었나"):
        st.markdown(
            f"- 모델: {g.model} (검증 {g.judge_model})\n"
            f"- 프롬프트: {g.draft_prompt}, {g.verify_prompt}\n"
            f"- 코드 커밋: `{g.commit_sha[:7]}`{' (커밋되지 않은 변경 있음)' if g.git_dirty else ''}\n"
            f"- 데이터 기준일: {g.data_snapshot} · {g.notice_no}\n"
            f"- 생성일: {g.generated_on} · 비용 ${g.cost_usd:.4f} · 호출 {g.llm_calls}회\n"
            f"- 내용 해시: `{g.content_sha256[:12]}…` ({g.hash_basis})"
        )


# --- 직접 분석 ----------------------------------------------------------------------------------


def _live_tab(runtime: UiRuntime) -> None:
    sid = st.session_state.setdefault("session_id", uuid.uuid4().hex)
    with st.container(key="ff-panel-live"):  # 회색 패널: 입력 칸과 분석 버튼
        _live_inputs(runtime, sid)
    result = st.session_state.get(RESULT_KEY)
    if result is not None:
        _show_result(result)
        if getattr(runtime, "wardrobe", None) is not None:
            wardrobe_tab.register_form(result)


def _analyzed_names() -> list[str]:
    result = st.session_state.get(RESULT_KEY)
    return [t.text for t in result.report.analysis.tokens] if result is not None else []


def _live_inputs(runtime: UiRuntime, sid: str) -> None:
    if not runtime.llm_enabled:
        st.info("이 환경은 AI 설명 없이 규정 판정과 근거만 보여 줍니다.")
    mode = st.radio("입력 방식", ["텍스트", "사진"], horizontal=True, key="input_mode")
    text, photo = None, None
    if mode == "텍스트":
        text = st.text_area(
            "전성분 (쉼표로 구분)", height=140, key="live_text", placeholder="정제수, 글리세린, …"
        )
    elif not runtime.photo_enabled:
        st.warning("이 환경에서는 사진 분석을 쓸 수 없습니다. 성분표를 글자로 붙여 넣어 주세요.")
    else:
        upload = st.file_uploader(
            "성분표 사진",
            type=["jpg", "jpeg", "png", "webp"],
            key=f"live_photo_{st.session_state.get(RESET_KEY, 0)}",
        )
        photo = upload.getvalue() if upload is not None else None
        st.caption(PHOTO_NOTICE)
    pregnant = st.checkbox("임신·수유 중입니다", key="live_pregnant")
    allergies = st.text_input(
        "알레르기가 있는 성분 (선택)", help=ALLERGY_HELP, key="live_allergies"
    )
    st.caption(ALLERGY_SCOPE_NOTE)
    usage_box = st.empty()  # 남은 횟수는 분석을 끝낸 뒤에 채운다(그 전에 그리면 한 번 늦다)
    if st.button("분석하기", type="primary", key="live_run"):
        profile = Profile(
            pregnant_or_nursing=pregnant,
            allergies=split_names(allergies),
        )
        request = AnalysisRequest(
            text=text if mode == "텍스트" else None,
            image_bytes=photo if mode == "사진" else None,
            profile=profile,
            mode="full" if runtime.llm_enabled else "deterministic",
        )
        st.session_state[RESULT_KEY] = _analyze(runtime, request, sid)
    st.button("새로 입력", key="live_reset", on_click=_reset_live)
    _show_usage(usage_box, runtime, sid)


def _reset_live() -> None:
    """다음 제품을 넣게 성분표·사진·결과를 비운다.

    임신·수유 체크와 알레르기는 제품이 아니라 사용자에 대한 정보라 남긴다. 지우면 다음 분석에서
    알레르기 확인이 말없이 빠진다. 남은 횟수와 화장대도 그대로다.
    """
    st.session_state["live_text"] = ""
    st.session_state.pop(RESULT_KEY, None)
    ask_tabs.clear()
    st.session_state[RESET_KEY] = st.session_state.get(RESET_KEY, 0) + 1


def _show_usage(box, runtime: UiRuntime, sid: str) -> None:  # type: ignore[no-untyped-def]
    try:
        usage = runtime.limiter.usage(sid)
    except ApiUnavailableError:  # HTTP 모드에서 서버가 사라졌다. 화면은 계속 그린다
        box.caption(USAGE_UNKNOWN_MESSAGE)
        return
    box.caption(
        f"오늘 남은 분석 {usage.daily_remaining}회 (사진 {usage.daily_photo_remaining}회) · "
        f"이 화면 {usage.session_remaining}회 (사진 {usage.session_photo_remaining}회)"
    )


def _analyze(runtime: UiRuntime, request: AnalysisRequest, sid: str) -> ResultEvent | None:
    """진행 단계를 그리며 분석한다. 실패는 사용자에게 보일 문장으로 바꾼다(내부 정보는 싣지 않는다)."""
    try:
        with st.status("분석 중…", expanded=True) as status:
            result = None
            for event in runtime.analysis.stream(request, sid):
                if isinstance(event, ProgressEvent):
                    retry = (
                        f" ({event.attempt}번째 시도)"
                        if event.attempt and event.attempt > 1
                        else ""
                    )
                    status.write(f"{event.label} 완료{retry}")
                elif isinstance(event, ResultEvent):
                    result = event
            status.update(label="분석 완료", state="complete", expanded=False)
        return result
    except InvalidRequestError as error:
        st.error(error.message)
    except LimitExceededError as error:
        st.warning(str(error))
    except ApiUnavailableError:  # 주소·입력 내용은 예외에도 없다
        st.error(SERVER_DOWN_MESSAGE)
    except Exception:  # 내부 정보나 입력 내용을 화면에 싣지 않는다
        st.error("분석 중 문제가 생겼습니다. 잠시 뒤 다시 시도해 주세요.")
    return None


def _show_result(result: ResultEvent) -> None:
    if result.degraded_reason:
        reason = DEGRADE_MESSAGES.get(result.degraded_reason, "")
        st.info(f"{reason} AI 설명 없이 판정과 근거만 보여 드립니다.".strip())
    render_report(build_report_view(result.report), "live")


# --- 리포트 그리기 -------------------------------------------------------------------------------


def render_report(view: ReportView, scope: str = "report") -> None:
    """라벨 → 요약 → 판정 카드 → 내가 표시한 정보 → 투명성 → AI 설명(접힘). 카드가 설명보다 먼저다.

    `scope`는 같은 화면에 리포트가 둘(예시·직접 분석)일 때 카드 id가 겹치지 않게 하는 접두사다.
    """
    st.markdown(ui_html.label_html(view.label, scope), unsafe_allow_html=True)
    st.markdown(ui_html.summary_html(view.summary), unsafe_allow_html=True)
    if view.medical_notice:
        st.warning(view.medical_notice)
    st.subheader("판정 카드")
    if view.empty_cards_message:
        st.info(view.empty_cards_message)
    for index, card in enumerate(view.cards):
        st.markdown(ui_html.card_html(card, index, scope), unsafe_allow_html=True)
    if view.profile_notes:
        st.subheader("내가 표시한 정보")
        st.markdown("\n".join(f"- {n}" for n in view.profile_notes))
    _transparency(view, scope)
    _explanation(view)


def _transparency(view: ReportView, scope: str) -> None:
    t = view.transparency
    with st.container(key=f"ff-transparency-{scope}"):  # 청회색 패널(판정 카드와 다른 구역)
        st.subheader("검사하지 못한 것과 근거 없음")
        if t.unchecked:
            st.markdown(
                "**검사하지 못한 성분** — 정규화가 불확실해 판정에 쓰지 않았습니다. 후보는 참고용입니다."
            )
            for u in t.unchecked:
                candidates = f" (후보: {', '.join(u.candidates)})" if u.candidates else ""
                st.markdown(f"- {u.token}{candidates}")
        if t.out_of_scope:
            st.markdown(
                "**검사 범위 밖** — 색소는 별표 1·2가 아니라 다른 고시 소관이라 판단하지 않았습니다."
            )
            st.markdown("\n".join(f"- {o.token}" for o in t.out_of_scope))
        if t.no_knowledge:
            st.markdown("**공식 근거 없음** — 규정에는 있지만 설명에 쓸 공식 지식 문서가 없습니다.")
            st.markdown("\n".join(f"- {n}" for n in t.no_knowledge))
        if t.not_identified:
            st.markdown("**성분을 확실히 식별하지 못해 지식을 찾지 않음**")
            st.markdown("\n".join(f"- {n}" for n in t.not_identified))
        if t.no_hit:
            st.markdown(
                f"**규정 해당 없음 {len(t.no_hit)}개** — 고시 별표 1·2에서 찾지 못한 성분입니다. "
                "찾지 못했다는 것이 안전하다는 뜻은 아닙니다."
            )
            st.markdown(", ".join(t.no_hit))


def _explanation(view: ReportView) -> None:
    ex = view.explanation
    footnotes = {f.id: f for f in view.footnotes}
    with st.expander(ex.title, expanded=False):
        if not ex.claims:
            st.caption("표시할 설명 문장이 없습니다.")
        for claim in ex.claims:
            tag = "(고정 문장) " if claim.fixed else ""
            marks = " ".join(f"[{i}]" for i in claim.source_ids)
            st.markdown(f"- {tag}{claim.text} {marks}")
            if claim.source_ids:
                cols = st.columns(min(len(claim.source_ids), 6) + 1)
                for col, source_id in zip(cols, claim.source_ids, strict=False):
                    note = footnotes.get(source_id)
                    if note is None:
                        continue
                    with col.popover(source_id):
                        st.markdown(f"**{note.kind} 근거 · {note.ingredient}**")
                        st.markdown(note.text)
                        st.caption(f"출처: {note.source}")
                        if note.url:
                            st.markdown(f"[원문 보기]({note.url})")
    if ex.excluded or ex.other_notes:
        with st.expander(f"확인 필요·한계 {len(ex.excluded) + len(ex.other_notes)}건"):
            if ex.excluded:
                st.caption("검증을 통과하지 못해 리포트에서 뺀 문장입니다(앞부분만 기록됩니다).")
            st.markdown("\n".join(f"- {n}" for n in [*ex.excluded, *ex.other_notes]))
