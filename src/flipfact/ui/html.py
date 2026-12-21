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

from flipfact.ui.view import CardView, LabelToken, RuleView

LEGEND = (
    "형광펜 = 고시 별표에서 판정이 나온 성분(누르면 카드가 뒤집힙니다) · 점선 = 검사하지 못한 성분"
)
FLIP_TO_BACK = "뒷면 보기 — 별표 번호·한도·출처"
FLIP_TO_FRONT = "앞면으로"
UNCHECKED_MARK = "검사 못함"


def card_id(scope: str, index: int) -> str:
    return f"{scope}-card-{index}"


def label_id(scope: str) -> str:
    return f"{scope}-label"


_NUMBER = re.compile(r"\d+(?:[-.,]\d+)*%?")


def _e(text: str) -> str:
    return escape(text, quote=True)


def _num(text: str) -> str:
    """이스케이프한 글자에서 숫자(한도·별표 번호·날짜)만 고정폭 span으로 감싼다."""
    out, last = [], 0
    for match in _NUMBER.finditer(text):
        out.append(_e(text[last : match.start()]))
        out.append(f'<span class="ff-num">{_e(match.group())}</span>')
        last = match.end()
    out.append(_e(text[last:]))
    return "".join(out)


def stamp_html(status: str, word: str) -> str:
    return f'<span class="ff-stamp ff-stamp-{_e(status)}">{_e(word)}</span>'


def summary_html(line: str) -> str:
    return f'<div class="ff-summary">{_e(line)}</div>'


def label_html(tokens: list[LabelToken], scope: str) -> str:
    """입력한 전성분을 라벨 글씨처럼. 판정이 있는 성분만 형광펜, 검사하지 못한 성분은 점선."""
    parts = []
    for token in tokens:
        text = _e(token.text)
        if token.kind in ("confirmed", "conditional", "possible") and token.card_index is not None:
            word = {"confirmed": "확정", "conditional": "조건부", "possible": "가능"}[token.kind]
            href = f"#{card_id(scope, token.card_index)}"
            parts.append(
                f'<a class="ff-hl ff-hl-{token.kind}" href="{href}">{text}<sup>{word}</sup></a>'
            )
        elif token.kind == "unchecked":
            parts.append(f'<span class="ff-unchecked">{text}<sup>{UNCHECKED_MARK}</sup></span>')
        else:
            parts.append(text)
    return (
        f'<div class="ff-label" id="{label_id(scope)}">'
        '<div class="ff-label-title">전성분 · 입력한 성분표</div>'
        f'<p class="ff-label-body">{", ".join(parts)}</p>'
        f'<p class="ff-legend">{_e(LEGEND)}</p>'
        "</div>"
    )


def card_html(card: CardView, index: int, scope: str) -> str:
    cid = card_id(scope, index)
    note = f'<p class="ff-note">{_e(card.status_note)}</p>' if card.status_note else ""
    lines = "".join(f"<li>{_num(_front_line(r))}</li>" for r in card.rules)
    front = (
        '<div class="ff-face ff-front">'
        f'<div class="ff-card-head"><span class="ff-name">{_e(card.token)}</span>'
        f"{stamp_html(card.status, card.status_label)}</div>"
        f"{note}"
        f'<ul class="ff-lines">{lines}</ul>'
        f'<a class="ff-flip" href="#{cid}">{_e(FLIP_TO_BACK)}</a>'
        "</div>"
    )
    back = (
        '<div class="ff-face ff-back">'
        f'<div class="ff-card-head"><span class="ff-name">{_e(card.token)}</span>'
        f"{stamp_html(card.status, card.status_label)}</div>"
        f"{''.join(_rule_html(r) for r in card.rules)}"
        f'<a class="ff-flip" href="#{label_id(scope)}">{_e(FLIP_TO_FRONT)}</a>'
        "</div>"
    )
    return (
        f'<section class="ff-card ff-card-{_e(card.status)}" id="{cid}" '
        f'aria-label="{_e(card.token)} {_e(card.status_label)}">'
        f'<div class="ff-card-inner">{front}{back}</div></section>'
    )


def _front_line(rule: RuleView) -> str:
    return " · ".join(p for p in (rule.kind, rule.label, rule.limit) if p)


def _row(name: str, value: str) -> str:
    return f"<dt>{_e(name)}</dt><dd>{value}</dd>"


def _rule_html(rule: RuleView) -> str:
    rows = [
        _row("구분", _num(f"{rule.kind} · {rule.label}")),
        _row("항목", _e(rule.name)),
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
