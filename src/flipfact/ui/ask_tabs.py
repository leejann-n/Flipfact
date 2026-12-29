# ruff: noqa: E501  (한국어 화면 문구 줄 길이)
"""비교 · 회수 조회 · 물어보기 탭. 그리기만 하고 판단은 서비스가 한다 (Phase 09, ADR-051).

직접 모드와 HTTP 모드의 부품이 같은 동작(`compare`, `lookup`, `ask`)을 가지므로 화면은 구별하지 않는다.
"""

from __future__ import annotations

import uuid

import streamlit as st

from flipfact.clients.flipfact_api import ApiUnavailableError
from flipfact.normalize.parser import split_names
from flipfact.recall.matcher import RecallResult
from flipfact.regulation.models import Violation
from flipfact.service.limits import DEGRADE_MESSAGES
from flipfact.service.models import InvalidRequestError, Profile
from flipfact.service.recall import RECALL_NO_DATA, RECALL_SCOPE, RECALL_SOURCE
from flipfact.ui.view import (
    STAMP_CONDITIONAL,
    STAMP_LIMIT,
    STAMP_PROHIBITED,
    STATUS_NOTE,
)

ASK_KEY = "ask_result"
FOCUS_KEY = "ask_focus"

SERVER_DOWN = "분석 서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요."
FAILED = "처리 중 문제가 생겼습니다. 잠시 뒤 다시 시도해 주세요."
NOT_SAFE = "규정에 걸린 성분이 없거나 적다는 것이 안전하다는 뜻은 아닙니다."
ASK_SENDS = "질문과 직전 분석의 성분 이름은 어떤 요청인지 알아내려고 Anthropic API로 전송됩니다. 서버에 저장하지 않습니다."
ASK_NO_LLM = "이 환경은 AI를 쓰지 않고 낱말 규칙으로 질문을 나눕니다. 정확도가 낮습니다."
ASK_LIMITS = {
    "ask_session_limit": "이 화면의 AI 질문 한도를 모두 썼습니다.",
    "ask_daily_limit": "오늘 서비스 전체의 AI 질문 한도를 모두 썼습니다.",
}


def clear() -> None:
    """성분표를 새로 입력할 때 직전 답과 대화 상태를 비운다."""
    st.session_state.pop(ASK_KEY, None)
    st.session_state.pop(FOCUS_KEY, None)


def _call(action):  # type: ignore[no-untyped-def]
    """실패는 사용자에게 보일 문장으로 바꾼다(내부 정보와 입력은 싣지 않는다)."""
    try:
        return action()
    except InvalidRequestError as error:
        st.error(error.message)
    except ApiUnavailableError:
        st.error(SERVER_DOWN)
    except Exception:
        st.error(FAILED)
    return None


def violation_line(v: Violation) -> str:
    """규칙 한 줄. 규정 종류(금지·사용한도)를 앞에 적고, 같은 문구는 한 번만 적는다."""
    if v.type == "restricted":
        kind = STAMP_LIMIT
    else:
        kind = STAMP_CONDITIONAL if v.conditional else STAMP_PROHIBITED
    if v.status == "possible":
        kind = f"해당 가능성(확정 아님) · {kind}"
    parts = [p for p in (v.rule_name, v.limit_raw, v.condition, v.condition_text) if p]
    return f"{kind} · {' / '.join(dict.fromkeys(parts))} ({v.source_id})"


def _rules(violations: list[Violation]) -> None:
    """규칙 줄과, 그 판정을 어떻게 읽어야 하는지(직접 분석 탭과 같은 설명)."""
    if not violations:
        return
    st.markdown("".join(f"\n- {violation_line(v)}" for v in violations))
    notes = [
        STATUS_NOTE["conditional"] for v in violations if v.conditional and v.type == "prohibited"
    ]
    notes += [STATUS_NOTE["possible"] for v in violations if v.status == "possible"]
    notes += [v.uncertainty for v in violations if v.uncertainty]
    for note in dict.fromkeys(notes):
        st.caption(note)


# --- 비교 ---------------------------------------------------------------------------------------


def render_compare(service) -> None:  # type: ignore[no-untyped-def]
    st.caption(
        "두 제품의 전성분을 붙여 넣으면 겹치는 성분과 규정에 걸린 성분을 나란히 봅니다. AI를 쓰지 않습니다."
    )
    text_a = st.text_area("첫 번째 제품의 전성분", height=110, key="cmp_a")
    text_b = st.text_area("두 번째 제품의 전성분", height=110, key="cmp_b")
    pregnant = st.checkbox("임신·수유 중입니다", key="cmp_pregnant")
    allergies = st.text_input("알레르기가 있는 성분 (선택)", key="cmp_allergies")
    if not st.button("비교하기", type="primary", key="cmp_run"):
        return
    profile = Profile(pregnant_or_nursing=pregnant, allergies=split_names(allergies))
    result = _call(lambda: service.compare(text_a, text_b, profile))
    if result is None:
        return
    for title, items in (
        ("두 제품에 모두 있는 성분", result.common),
        ("첫 번째에만 있는 성분", result.only_a),
        ("두 번째에만 있는 성분", result.only_b),
    ):
        st.markdown(f"**{title} {len(items)}개**")
        if items:
            st.markdown(", ".join(i.name for i in items))
    for title, names in (("첫 번째", result.uncompared_a), ("두 번째", result.uncompared_b)):
        if names:
            st.markdown(f"**{title}에서 비교하지 못한 이름** — {', '.join(names)}")
    for title, flagged, allergy_items in (
        ("첫 번째", result.flagged_a, result.allergies_a),
        ("두 번째", result.flagged_b, result.allergies_b),
    ):
        st.subheader(f"{title} 제품: 규정에 걸린 성분 {len(flagged)}개")
        for item in flagged:
            st.markdown(f"**{item.name}**")
            _rules(item.violations)
        for allergy in allergy_items:
            st.markdown(f"- {allergy.message}")
    for note in result.notes:
        st.caption(note)
    st.caption(NOT_SAFE)
    st.caption(result.disclaimer)


# --- 회수 조회 -----------------------------------------------------------------------------------


def _basis(view) -> str:  # type: ignore[no-untyped-def]
    day = f"{view.snapshot[:4]}-{view.snapshot[4:6]}-{view.snapshot[6:]}"
    return f"{day} 수집 자료 {view.total}건 중 {view.open_count}건이 공개 기간 안입니다."


def _candidates(result: RecallResult) -> None:
    for candidate in result.candidates:
        r = candidate.record
        with st.container(border=True):
            st.text(f"{r.item_name} · {r.company}")
            st.text(f"회수 사유: {r.reason}")
            st.text(
                f"회수 명령일 {r.command_date} · 공개 종료일 {r.open_end_date} · 제조번호 {r.make_no or '-'}"
            )
            if r.note:
                st.text(r.note)


def render_recalls(lookup) -> None:  # type: ignore[no-untyped-def]
    st.info(RECALL_SCOPE)
    view = _call(lambda: lookup.lookup(""))
    if view is None:
        return
    if not view.available:
        st.warning(RECALL_NO_DATA)
        return
    st.caption(_basis(view))
    st.caption(RECALL_SOURCE)
    name = st.text_input(
        "제품 이름",
        key="recall_name",
        max_chars=200,
        help="포장에 적힌 전체 이름을 넣어 주세요. 일부만 넣으면 찾지 못합니다.",
    )
    st.caption("포장에 적힌 전체 제품 이름을 넣어 주세요. 일부만 넣으면 찾지 못합니다.")
    if st.button("조회하기", type="primary", key="recall_run"):
        found = _call(lambda: lookup.lookup(name))
        if found is not None and found.result is None:
            st.warning("조회할 제품 이름을 적어 주세요.")
        elif found is not None:
            st.markdown(found.result.message)
            _candidates(found.result)


# --- 물어보기 ------------------------------------------------------------------------------------


def render_ask(service, llm_enabled: bool, names: list[str]) -> None:  # type: ignore[no-untyped-def]
    """`names`는 직전에 분석한 성분 표기다. 후속 질문("그 성분")에 쓴다."""
    sid = st.session_state.setdefault("session_id", uuid.uuid4().hex)
    st.caption(ASK_SENDS if llm_enabled else ASK_NO_LLM)
    if names:
        st.caption(f"'직접 분석'의 직전 분석 성분 {len(names)}개를 참고합니다.")
    question = st.text_input("성분이나 사용법을 물어보세요", key="ask_question", max_chars=500)
    if st.button("물어보기", type="primary", key="ask_run"):
        result = _call(
            lambda: service.ask(
                question,
                label_text=", ".join(names) or None,
                focus=st.session_state.get(FOCUS_KEY, []),
                session_id=sid,
            )
        )
        if result is None:
            st.session_state.pop(ASK_KEY, None)
        else:
            st.session_state[ASK_KEY] = result
            st.session_state[FOCUS_KEY] = result.focus
    if ASK_KEY in st.session_state:
        _answer(st.session_state[ASK_KEY])


def _answer(result) -> None:  # type: ignore[no-untyped-def]
    reply = result.reply
    st.warning(reply.medical_notice)
    if result.fallback_notice:
        reason = result.fallback_reason
        why = ASK_LIMITS.get(reason) or DEGRADE_MESSAGES.get(reason, "")
        st.info(f"{why} {result.fallback_notice}".strip())
    st.markdown(reply.message)
    if reply.qa:
        for item in reply.qa.ingredients:
            st.markdown(f"**{item.name}**")
            _rules(item.violations)
            if item.rule_note:
                st.caption(item.rule_note)
            for evidence in item.knowledge:
                links = " ".join(f"[원문 {i}]({u})" for i, u in enumerate(evidence.source_urls, 1))
                st.markdown(f"- {evidence.text} {links}")
            if item.note:
                st.caption(item.note)
        if reply.qa.unresolved:
            st.text(f"확인하지 못한 이름: {', '.join(reply.qa.unresolved)}")
    if reply.recall:
        st.text(f"조회한 이름: {reply.recall.query}")
        _candidates(reply.recall)
        st.caption(RECALL_SCOPE)
        st.caption(RECALL_SOURCE)
    st.caption(reply.disclaimer)
