"""화면에 쓰는 HTML 조각을 만든다. 새 판단 없이 `view.py`가 정리한 데이터를 모양으로만 바꾼다.

- 사용자 입력과 리포트 문장은 모두 `html.escape`를 거친다. 링크는 https 주소만 허용한다.
- 마크다운에 섞여 들어가므로 **한 줄**로 만든다(빈 줄은 HTML 블록을 끊고, 들여쓰기는
  코드 블록이 된다).
- 카드 뒤집기는 JS 없이 CSS `:target`으로 한다. 성분(또는 "뒷면 보기")을 누르면 주소가
  `#카드id`가 되어 그 카드만 뒤집히고, "앞면으로"를 누르면 `#라벨id`로 가서 되돌아간다.
  뒷면 글자는 항상 화면 구조 안에 있어 스크린리더와 인쇄에서도 읽힌다.
"""

from __future__ import annotations

import re
from html import escape

from flipfact.ui.view import CardView, LabelToken, RuleView, SummaryView, front_line

LEGEND = "형광펜 = 고시 별표에 해당하는 성분(누르면 카드가 뒤집힙니다) · 점선 = 검사하지 못한 성분"
LEGEND_CONDITION = (
    "* 한도에 덧붙은 설명이 있음, 카드에서 확인"  # 라벨에 * 가 하나라도 있을 때만 범례에 붙인다
)
CONDITION_MARK = "*"
CERTAINTY_TITLE = (
    "매칭 확실성"  # 확정·조건부·가능: 성분 이름이 별표의 규칙에 맞는다고 얼마나 확실한가
)
FLIP_TO_BACK = "뒷면 보기 — 별표 번호·한도·출처"
FLIP_TO_FRONT = "앞면으로"
UNCHECKED_MARK = "검사 못함"


def card_id(scope: str, index: int) -> str:
    return f"{scope}-card-{index}"


def label_id(scope: str) -> str:
    return f"{scope}-label"


_NUMBER = re.compile(r"\d+(?:[-.,]\d+)*%?")
# 하이픈이 든 이름·번호(d-리모넨, 2,4-헥사디에노익애씨드, 2026-19호).
# 브라우저는 하이픈 뒤에서 줄을 바꾼다.
_HYPHEN_CHUNK = re.compile(r"[A-Za-z0-9][A-Za-z0-9,.]*(?:-[A-Za-z0-9가-힣][A-Za-z0-9가-힣,.]*)+")


def _e(text: str) -> str:
    return escape(text, quote=True)


def _num(text: str) -> str:
    """이스케이프한 글자에서 숫자(한도·별표 번호·날짜)만 고정폭 span으로 감싼다.

    하이픈이 든 이름·번호는 줄이 바뀌어도 끊기지 않게 `ff-nb` 한 덩어리로 묶는다.
    """
    out, last = [], 0
    for match in _HYPHEN_CHUNK.finditer(text):
        out.append(_numbers(text[last : match.start()]))
        out.append(f'<span class="ff-nb">{_numbers(match.group())}</span>')
        last = match.end()
    out.append(_numbers(text[last:]))
    return "".join(out)


def _numbers(text: str) -> str:
    out, last = [], 0
    for match in _NUMBER.finditer(text):
        out.append(_e(text[last : match.start()]))
        out.append(f'<span class="ff-num">{_e(match.group())}</span>')
        last = match.end()
    out.append(_e(text[last:]))
    return "".join(out)


def stamp_html(kind: str, word: str) -> str:
    """도장 = 규정 종류(금지 / 조건부 금지 / 사용한도 …). 매칭 확실성은 도장에 쓰지 않는다."""
    return f'<span class="ff-stamp ff-stamp-{_e(kind)}">{_num(word)}</span>'


def certainty_html(status_label: str) -> str:
    return (
        f'<p class="ff-cert">{CERTAINTY_TITLE} <span class="ff-chip">{_e(status_label)}</span></p>'
    )


def summary_html(summary: SummaryView) -> str:
    """요약: 종류별 성분 수를 작은 상자(칩) 여러 개로. 0인 칸은 `ff-count-zero`로 연하게 한다.

    칩 묶음의 글자 설명(`aria-label`)은 예전 한 줄 문장과 같다. 숫자만 고정폭이다.
    """
    chips = "".join(
        f'<span class="ff-count ff-count-{_e(item.key)}'
        f'{" ff-count-zero" if item.count == 0 else ""}">'
        f'<span class="ff-count-label">{_e(item.label)}</span>'
        f'<span class="ff-count-num ff-num">{item.count}</span></span>'
        for item in summary.items
    )
    return f'<div class="ff-summary" role="group" aria-label="{_e(summary.line)}">{chips}</div>'


def focus_html(items: list[str]) -> str:
    """ "이 예시가 보여 주는 것" 목록. 작고 촘촘하게 그린다(마크다운 기본 목록은 너무 크다)."""
    if not items:
        return ""
    lis = "".join(f"<li>{_e(item)}</li>" for item in items)
    return (
        '<div class="ff-focus"><p class="ff-focus-title">이 예시가 보여 주는 것</p>'
        f'<ul class="ff-focus-list">{lis}</ul></div>'
    )


def _label_part(token: LabelToken, scope: str) -> str:
    text = _e(token.text)
    if token.kind in ("confirmed", "conditional", "possible") and token.card_index is not None:
        href = f"#{card_id(scope, token.card_index)}"
        sup = ""
        if token.stamp and token.stamp_word:
            mark = CONDITION_MARK if token.stamp_condition else ""
            sup = f'<sup class="ff-sup-{_e(token.stamp)}">{_num(token.stamp_word)}{mark}</sup>'
        return f'<a class="ff-hl" href="{href}">{text}{sup}</a>'
    if token.kind == "unchecked":
        return f'<span class="ff-unchecked">{text}<sup>{UNCHECKED_MARK}</sup></span>'
    return text


def label_html(tokens: list[LabelToken], scope: str) -> str:
    """입력한 전성분을 라벨 글씨처럼. 판정이 있는 성분만 형광펜(한 색), 검사하지 못한 성분은 점선.

    성분 하나는 쉼표까지 `ff-ing` 한 덩어리라서 줄이 바뀔 때 성분 이름 중간이 끊기지 않는다.
    """
    last = len(tokens) - 1
    legend = LEGEND + (f" · {LEGEND_CONDITION}" if any(t.stamp_condition for t in tokens) else "")
    parts = [
        f'<span class="ff-ing">{_label_part(token, scope)}{"," if i < last else ""}</span>'
        for i, token in enumerate(tokens)
    ]
    return (
        f'<div class="ff-label" id="{label_id(scope)}">'
        '<div class="ff-label-title">전성분 · 입력한 성분표</div>'
        f'<p class="ff-label-body">{" ".join(parts)}</p>'
        f'<p class="ff-legend">{_e(legend)}</p>'
        "</div>"
    )


def card_html(card: CardView, index: int, scope: str) -> str:
    cid = card_id(scope, index)
    note = f'<p class="ff-note">{_e(card.status_note)}</p>' if card.status_note else ""
    lines = "".join(f"<li>{_num(front_line(r))}</li>" for r in card.rules)
    cert = certainty_html(card.status_label)
    front = (
        '<div class="ff-face ff-front">'
        f'<div class="ff-card-head"><span class="ff-name">{_e(card.token)}</span>'
        f"{stamp_html(card.stamp, card.stamp_word)}</div>"
        f"{cert}{note}"
        f'<ul class="ff-lines">{lines}</ul>'
        f'<a class="ff-flip" href="#{cid}">{_e(FLIP_TO_BACK)}</a>'
        "</div>"
    )
    back = (
        '<div class="ff-face ff-back">'
        f'<div class="ff-card-head"><span class="ff-name">{_e(card.token)}</span>'
        f"{stamp_html(card.stamp, card.stamp_word)}</div>"
        f"{cert}"
        f"{''.join(_rule_html(r) for r in card.rules)}"
        f'<a class="ff-flip" href="#{label_id(scope)}">{_e(FLIP_TO_FRONT)}</a>'
        "</div>"
    )
    return (
        f'<section class="ff-card ff-card-{_e(card.stamp)}" id="{cid}" '
        f'aria-label="{_e(card.token)} {_e(card.stamp_word)}, '
        f'{CERTAINTY_TITLE} {_e(card.status_label)}">'
        f'<div class="ff-card-inner">{front}{back}</div></section>'
    )


def _row(name: str, value: str) -> str:
    return f"<dt>{_e(name)}</dt><dd>{value}</dd>"


def _rule_html(rule: RuleView) -> str:
    rows = [
        _row("구분", _num(f"{rule.kind} · {rule.label}")),
        _row("항목", _num(rule.name)),
    ]
    if rule.limit:
        rows.append(_row("사용한도", _num(rule.limit)))
    if rule.remark:
        rows.append(_row("비고", _e(rule.remark)))
    if rule.condition_text:
        rows.append(_row("조건(별표 원문)", _e(rule.condition_text)))
    rows += [_row("각주", _e(f)) for f in rule.footnotes]
    if rule.limit_note:
        rows.append(_row("한계", _e(rule.limit_note)))
    rows.append(_row("근거", _source_html(rule)))
    return f'<dl class="ff-rule">{"".join(rows)}</dl>'


def _source_html(rule: RuleView) -> str:
    ident = _e(rule.source_id)
    link = f'<a href="{_e(rule.url)}">{ident}</a>' if rule.url.startswith("https://") else ident
    return f"{link} · {_num(rule.notice)} · {_e(rule.matched_by)}"
