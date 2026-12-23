""" "내 화장대" 탭 (ADR-045). 화장대는 화면 세션에만 있고 서버에 저장하지 않는다.

Streamlit은 조작할 때마다 스크립트를 다시 실행하므로 화장대를 `st.session_state`에 둔다. 값을 바꾸는
동작은 콜백(`on_click`·`on_change`)으로 해서 다시 그리기 전에 한 번만 적용한다.
사용자가 적은 이름은 `st.text`로만 그려 마크다운·HTML로 해석되지 않게 한다.
"""

from __future__ import annotations

import uuid
from collections.abc import MutableMapping

import streamlit as st
from pydantic import ValidationError

from flipfact import config
from flipfact.clients.flipfact_api import ApiUnavailableError
from flipfact.normalize.parser import split_names
from flipfact.personalize.wardrobe import (
    Product,
    ProductType,
    Wardrobe,
    WardrobeError,
    export_wardrobe,
    import_wardrobe,
)
from flipfact.service.limits import LimitExceededError
from flipfact.service.models import InvalidRequestError, Profile, ResultEvent
from flipfact.service.wardrobe import ROUTINE_SCOPE_NOTE, WardrobeReport

STATE_KEY = "wardrobe"
MESSAGE_KEY = "wd_message"
REPORT_KEY = "wd_report"
UPLOAD_KEY = "wd_upload"
# 불러올 때마다 올린다. 반응 위젯 키에 넣어 브라우저에 남은 옛 값이 불러온 값을 덮어쓰지 않게 한다
GENERATION_KEY = "wd_generation"
STORAGE_NOTICE = "화장대는 서버에 저장하지 않습니다. 새로고침하면 사라지니 파일로 내보내 두세요."
# 처음 온 사람이 파일부터 넣어야 하는 것으로 읽지 않게, 담는 방법을 먼저 알린다
START_GUIDE = (
    "처음이라면 파일은 필요 없습니다. '직접 분석' 탭에서 성분표를 분석한 뒤, "
    "결과 아래의 '내 화장대에 추가'를 열어 제품을 담으세요."
)
FILES_LABEL = "파일로 내보내기·불러오기 (전에 내보낸 화장대가 있다면 불러오세요)"
TYPE_LABELS = {
    ProductType.LEAVE_ON_SKIN: "바르고 두는 피부 제품(토너·세럼·크림)",
    ProductType.RINSE_OFF_SKIN: "씻어내는 피부 제품(클렌저·팩)",
    ProductType.SUNSCREEN: "자외선 차단제",
    ProductType.ASTRINGENT: "수렴로션",
    ProductType.PERFUME: "향수",
    ProductType.ANTIPERSPIRANT: "땀발생억제제",
    ProductType.DEODORANT: "체취 방지제(데오도런트)",
    ProductType.SOAP: "비누류",
    ProductType.DEPILATORY: "제모제",
    ProductType.DEPILATORY_WAX: "제모 왁스",
    ProductType.HAIR_DYE: "염모제",
    ProductType.BLEACH: "탈염·탈색제",
    ProductType.PERM: "펌제",
    ProductType.STRAIGHTENER: "헤어스트레이트너",
    ProductType.HAIR_OTHER: "그 밖의 두발용 제품",
    ProductType.SCRUB: "스크럽",
    ProductType.OTHER: "기타·모름",
}
SLOT_LABELS = {"am": "아침", "pm": "저녁"}
REACTION_LABELS = {None: "기록 안 함", "trouble": "트러블 있음", "ok": "괜찮음"}
STRENGTH_LABELS = {"prohibit": "금지 문구", "caution": "주의 문구"}
CERTAINTY_LABELS = {"applies": "해당합니다", "may_apply": "해당할 수 있습니다"}
REACTION_MESSAGES = {
    "need_more_trouble": "트러블이 있었던 제품을 2개 이상 기록하면 겹치는 성분을 찾아 드립니다.",
    "need_ok": "괜찮았던 제품도 1개 이상 기록해 주세요. 그래야 후보를 좁힐 수 있습니다.",
    "none_found": "트러블 제품에만 겹치는 성분을 찾지 못했습니다. 원인이 없다는 뜻은 아닙니다.",
}


def current() -> Wardrobe:
    return st.session_state.setdefault(STATE_KEY, Wardrobe())


def _set_products(products: list[Product]) -> None:
    st.session_state[STATE_KEY] = current().model_copy(update={"products": products})


def add_product(
    wardrobe: Wardrobe, name: str, kind: ProductType, slots: list[str], names: list[str]
) -> tuple[Wardrobe, int]:
    """제품을 더한 새 화장대와, 너무 길거나 많아서 뺀 성분 수. 못 더하면 ValueError(화면 문구)."""
    if len(wardrobe.products) >= config.WARDROBE_MAX_PRODUCTS:
        raise ValueError(f"제품은 {config.WARDROBE_MAX_PRODUCTS}개까지 등록할 수 있습니다.")
    name = name.strip()
    if not 0 < len(name) <= config.WARDROBE_MAX_NAME_CHARS:
        raise ValueError(f"제품 이름을 {config.WARDROBE_MAX_NAME_CHARS}자 이하로 적어 주세요.")
    kept = [n for n in names if 0 < len(n) <= config.WARDROBE_MAX_INGREDIENT_CHARS]
    kept = kept[: config.WARDROBE_MAX_INGREDIENTS]
    product = Product(
        id=uuid.uuid4().hex[:12], name=name, product_type=kind, slots=slots, ingredients=kept
    )
    updated = wardrobe.model_copy(update={"products": [*wardrobe.products, product]})
    return updated, len(names) - len(kept)


def apply_import(state: MutableMapping, data: bytes | None) -> None:
    """불러오기 버튼을 눌렀을 때 한 번만 부른다. 실패하면 지금 화장대를 그대로 둔다."""
    if data is None:
        state[MESSAGE_KEY] = ("error", "불러올 파일을 먼저 골라 주세요.")
        return
    try:
        loaded = import_wardrobe(data)
    except WardrobeError as error:
        state[MESSAGE_KEY] = ("error", str(error))
        return
    state[GENERATION_KEY] = state[GENERATION_KEY] + 1 if GENERATION_KEY in state else 1
    state[STATE_KEY] = loaded
    state["live_pregnant"] = loaded.profile.pregnant_or_nursing
    state["live_allergies"] = ", ".join(loaded.profile.allergies)
    state[MESSAGE_KEY] = ("success", f"제품 {len(loaded.products)}개를 불러왔습니다.")


def _on_import() -> None:
    upload = st.session_state.get(UPLOAD_KEY)
    apply_import(st.session_state, upload.getvalue() if upload is not None else None)


def register_form(result: ResultEvent) -> None:
    """직접 분석 결과를 화장대에 담는다. 추가 분석은 하지 않는다."""
    names = [t.text for t in result.report.analysis.tokens]
    if not names:
        return
    with st.expander("내 화장대에 추가"):
        name = st.text_input(
            "제품 이름", key="wd_new_name", max_chars=config.WARDROBE_MAX_NAME_CHARS
        )
        kind = st.selectbox(
            "제품 유형", list(ProductType), format_func=TYPE_LABELS.__getitem__, key="wd_new_type"
        )
        slots = st.multiselect(
            "사용 시간 (비워 두면 가끔 사용)",
            list(SLOT_LABELS),
            default=["am"],
            format_func=SLOT_LABELS.__getitem__,
            key="wd_new_slots",
        )
        if st.button("추가", key="wd_add"):
            try:
                updated, skipped = add_product(current(), name, kind, slots, names)
            except ValueError as error:
                st.error(str(error))
                return
            st.session_state[STATE_KEY] = updated
            st.success("화장대에 추가했습니다. '내 화장대' 탭에서 확인해 주세요.")
            if skipped:
                st.warning(f"너무 길거나 많은 성분 {skipped}개는 담지 않았습니다.")


def _with_profile() -> Wardrobe | None:
    """직접 분석의 프로필 입력 칸을 화장대 프로필로 쓴다. 상한을 넘으면 None."""
    typed = str(st.session_state.get("live_allergies", ""))
    profile = Profile(
        pregnant_or_nursing=bool(st.session_state.get("live_pregnant", False)),
        allergies=split_names(typed),
    )
    try:
        return Wardrobe(profile=profile, products=current().products)
    except ValidationError:
        return None


def render(service) -> None:  # type: ignore[no-untyped-def]
    """`service`는 `check(wardrobe)`가 있는 것(직접 모드의 서비스 또는 HTTP 클라이언트)."""
    if not current().products:
        st.info(START_GUIDE)
    st.info(STORAGE_NOTICE)
    wardrobe = _with_profile()
    if wardrobe is None:
        st.error(
            f"알레르기 성분은 {config.SERVICE_MAX_ALLERGIES}개, 이름은 "
            f"{config.SERVICE_MAX_ALLERGY_CHARS}자 이하로 '직접 분석' 탭에서 고쳐 주세요."
        )
        return
    _files(wardrobe)
    _product_list(wardrobe)
    st.caption(ROUTINE_SCOPE_NOTE)
    if not wardrobe.products:
        return
    report = _report(service, wardrobe)
    if report is not None:
        _show(report, {p.id: p.name for p in wardrobe.products})


def _files(wardrobe: Wardrobe) -> None:
    with st.expander(FILES_LABEL):
        st.download_button(
            "내보내기",
            export_wardrobe(wardrobe),
            file_name="flipfact_wardrobe.json",
            mime="application/json",
            key="wd_export",
        )
        st.caption("파일에는 알레르기·임신 표시도 함께 담깁니다. 공유할 때 주의해 주세요.")
        st.file_uploader("화장대 파일", type=["json"], key=UPLOAD_KEY)
        st.button("불러오기 (지금 화장대를 바꿉니다)", on_click=_on_import, key="wd_import")
    message = st.session_state.pop(MESSAGE_KEY, None)
    if message:
        (st.error if message[0] == "error" else st.success)(message[1])


def _reaction_key(product_id: str) -> str:
    return f"wd_reaction_{st.session_state.get(GENERATION_KEY, 0)}_{product_id}"


def _on_reaction(product_id: str) -> None:
    value = st.session_state[_reaction_key(product_id)]
    _set_products(
        [
            p.model_copy(update={"reaction": value}) if p.id == product_id else p
            for p in current().products
        ]
    )


def _on_delete(product_id: str) -> None:
    _set_products([p for p in current().products if p.id != product_id])


def _product_list(wardrobe: Wardrobe) -> None:
    for product in wardrobe.products:
        slots = "·".join(SLOT_LABELS[s] for s in product.slots) or "가끔 사용"
        with st.container(border=True):
            st.text(product.name)
            st.caption(
                f"{TYPE_LABELS[product.product_type]} · {slots} · 성분 {len(product.ingredients)}개"
            )
            st.radio(
                "반응",
                list(REACTION_LABELS),
                index=list(REACTION_LABELS).index(product.reaction),
                format_func=REACTION_LABELS.__getitem__,
                horizontal=True,
                key=_reaction_key(product.id),
                on_change=_on_reaction,
                args=(product.id,),
            )
            st.button(
                "빼기", key=f"wd_delete_{product.id}", on_click=_on_delete, args=(product.id,)
            )


def _report(service, wardrobe: Wardrobe) -> WardrobeReport | None:  # type: ignore[no-untyped-def]
    """화장대가 바뀐 경우에만 다시 검사한다(화면을 다시 그릴 때마다 정규화하지 않게)."""
    key = export_wardrobe(wardrobe)
    cached = st.session_state.get(REPORT_KEY)
    if cached is not None and cached[0] == key:
        return cached[1]
    try:
        report = service.check(wardrobe)
    except (InvalidRequestError, LimitExceededError) as error:  # 상한·혼잡: 우리가 적은 안내다
        st.error(str(error))
        return None
    except ApiUnavailableError:
        st.error("화장대를 검사하지 못했습니다. 잠시 뒤 다시 시도해 주세요.")
        return None
    except Exception:  # 내부 정보나 입력 내용을 화면에 싣지 않는다
        st.error("화장대를 검사하는 중 문제가 생겼습니다.")
        return None
    st.session_state[REPORT_KEY] = (key, report)
    return report


def _names(ids: list[str], names: dict[str, str]) -> str:
    return "제품: " + ", ".join(names[i] for i in ids)


def _show(report: WardrobeReport, names: dict[str, str]) -> None:
    for product_id, count in report.unidentified.items():
        st.text(
            f"{names[product_id]}: 성분으로 확실히 확인하지 못한 항목 {count}개 "
            "(이 때문에 안내가 빠졌을 수 있습니다)"
        )
    st.subheader("루틴 주의 안내")
    if not report.routine:
        st.info(
            f"확인한 규칙 {report.rule_count}개 중 해당하는 안내가 없습니다. "
            "다른 주의할 점이 없다는 뜻은 아닙니다."
        )
    for notice in report.routine:
        with st.container(border=True):
            st.markdown(
                f"**{STRENGTH_LABELS[notice.strength]}** · {CERTAINTY_LABELS[notice.certainty]}"
            )
            st.markdown(notice.message)
            if notice.companion_note:
                st.caption(notice.companion_note)
            st.text(_names(notice.product_ids, names))
            st.markdown(f"출처: [{notice.source_title}]({notice.source_url})")
    _show_myths(report, names)
    _show_reaction(report)
    if report.profile_notes:
        st.subheader("내가 표시한 정보")
        for note in report.profile_notes:
            st.text(note)


def _show_myths(report: WardrobeReport, names: dict[str, str]) -> None:
    if not report.myths:
        return
    st.subheader("통념 체크")
    for myth in report.myths:
        with st.container(border=True):
            st.markdown(myth.message)
            st.text(_names(myth.product_ids, names))
            with st.expander(f"어디까지 조사했나 (조사일 {myth.checked_on})"):
                for source in myth.searched:
                    title = f"[{source.title}]({source.url})" if source.url else source.title
                    st.markdown(f"- {title}: {source.how}")


def _show_reaction(report: WardrobeReport) -> None:
    st.subheader("의심 성분 후보 (원인이라는 뜻은 아닙니다)")
    result = report.reaction
    if result.status != "ok":
        st.caption(REACTION_MESSAGES[result.status])
    for c in result.candidates:
        st.text(
            f"{c.name}: 트러블 제품 {c.trouble_total}개 중 {c.trouble_count}개에 있고, "
            "괜찮았던 제품에서는 확인되지 않았습니다."
        )
    if result.unidentified_count:
        st.caption(f"식별하지 못한 성분 {result.unidentified_count}개는 비교에서 뺐습니다.")
    if result.candidates:
        st.caption("증상이 계속되면 피부과 전문의와 상담하세요.")
