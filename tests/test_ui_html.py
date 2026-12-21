"""라벨·카드·도장 HTML 조립. 입력은 이스케이프하고, 마크다운에 섞여도 깨지지 않아야 한다."""

import re
from pathlib import Path

import pytest

from flipfact import config
from flipfact.demo.examples import load_examples
from flipfact.ui import html as ui
from flipfact.ui.view import CardView, LabelToken, RuleView, build_report_view

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = {e.id: e for e in load_examples(ROOT / config.DEMO_DIR / "examples")}


def plain(html: str) -> str:
    """태그를 떼고 글자만 본다(숫자를 고정폭 span으로 감싸도 글자는 그대로여야 한다)."""
    return re.sub(r"<[^>]+>", "", html)


def rule(**over) -> RuleView:  # type: ignore[no-untyped-def]
    base = dict(
        kind="제한",
        label="별표 2(보존제)",
        name="소르빅애씨드 및 그 염류",
        limit="소르빅애씨드로서 0.6%",
        limit_note="함량을 알 수 없어 한도 준수 여부는 판단하지 못한다",
        condition_text=None,
        remark="영유아용 제품류에는 사용금지",
        footnotes=[],
        matched_by="이름 일치",
        source_id="R1",
        notice="식품의약품안전처고시 제2026-19호 (시행 2026-03-18)",
        url="https://www.law.go.kr/example",
    )
    base.update(over)
    return RuleView(**base)


def card(token: str = "소르빅애씨드", status: str = "confirmed", **over) -> CardView:  # type: ignore[no-untyped-def]
    return CardView(
        token=token,
        status=status,  # type: ignore[arg-type]
        status_label={"confirmed": "확정", "conditional": "조건부", "possible": "가능"}[status],
        status_note=over.get("status_note", ""),
        rules=over.get("rules", [rule()]),
    )


def test_card_has_a_front_with_the_name_and_a_back_with_annex_limit_and_source() -> None:
    html = ui.card_html(card(), 0, "demo")

    front, back = html.split('class="ff-face ff-back"')
    assert "소르빅애씨드" in front and "확정" in front
    assert "별표 2(보존제)" in plain(back) and "소르빅애씨드로서 0.6%" in plain(back)
    assert 'href="https://www.law.go.kr/example"' in back and "R1" in back
    assert "식품의약품안전처고시 제2026-19호" in plain(back)


def test_the_stamp_always_carries_the_status_in_words_not_only_in_color() -> None:
    for status, word in (("confirmed", "확정"), ("conditional", "조건부"), ("possible", "가능")):
        html = ui.card_html(card(status=status), 0, "demo")

        assert f'class="ff-stamp ff-stamp-{status}">{word}</span>' in html


def test_flip_links_point_at_the_card_and_back_to_the_label() -> None:
    html = ui.card_html(card(), 2, "live")

    assert 'id="live-card-2"' in html
    assert 'href="#live-card-2"' in html  # 앞면의 "뒷면 보기"
    assert 'href="#live-label"' in html  # 뒷면의 "앞면으로"


def test_ids_differ_between_the_example_tab_and_the_live_tab() -> None:
    assert ui.card_id("demo", 0) != ui.card_id("live", 0)
    assert ui.label_id("demo") != ui.label_id("live")


def test_user_text_is_escaped_in_cards_and_labels() -> None:
    evil = "<script>alert(1)</script>"
    cards = ui.card_html(card(token=evil, rules=[rule(name=evil, remark=evil)]), 0, "demo")
    label = ui.label_html([LabelToken(text=evil, kind="plain", card_index=None)], "demo")

    for html in (cards, label):
        assert "<script" not in html and "&lt;script&gt;" in html


def test_only_https_source_links_become_anchors() -> None:
    for url in ("javascript:alert(1)", "http://insecure.example.com", "data:text/html,x"):
        html = ui.card_html(card(rules=[rule(url=url)]), 0, "demo")

        assert url not in html  # 위험한 주소는 링크로도 글자로도 싣지 않는다
        assert "R1" in html  # 근거 번호는 남는다


def test_label_marks_only_tokens_with_a_verdict_and_links_them_to_their_cards() -> None:
    tokens = [
        LabelToken(text="정제수", kind="plain", card_index=None),
        LabelToken(text="메탄올", kind="confirmed", card_index=0),
        LabelToken(text="리모넨", kind="conditional", card_index=1),
        LabelToken(text="폴리소베이트", kind="unchecked", card_index=None),
    ]

    html = ui.label_html(tokens, "demo")

    assert 'id="demo-label"' in html
    assert '<a class="ff-hl ff-hl-confirmed" href="#demo-card-0">메탄올<sup>확정</sup></a>' in html
    assert (
        '<a class="ff-hl ff-hl-conditional" href="#demo-card-1">리모넨<sup>조건부</sup></a>' in html
    )
    assert '<span class="ff-unchecked">폴리소베이트<sup>검사 못함</sup></span>' in html
    assert "정제수" in html and "ff-hl" not in html.split("정제수")[0].split("메탄올")[-1]
    assert "형광펜" in html  # 범례: 무엇을 뜻하는지 글로 적는다


def test_label_keeps_the_comma_separated_reading_order() -> None:
    tokens = [LabelToken(text=t, kind="plain", card_index=None) for t in ("가", "나", "다")]

    body = ui.label_html(tokens, "demo")

    assert body.index("가") < body.index("나") < body.index("다") and "가, 나, 다" in body.replace(
        "</span>", ""
    )


@pytest.mark.parametrize("example", ["basic", "transparency", "profile"])
def test_generated_html_is_safe_inside_markdown(example: str) -> None:
    """빈 줄은 마크다운 HTML 블록을 끊고, 네 칸 들여쓰기는 코드 블록이 된다."""
    view = build_report_view(EXAMPLES[example].report)
    parts = [ui.label_html(view.label, "demo"), ui.summary_html(view.summary.line)]
    parts += [ui.card_html(c, i, "demo") for i, c in enumerate(view.cards)]

    for html in parts:
        assert "\n" not in html and html.startswith("<")


def test_only_the_numbers_are_wrapped_for_monospace_not_the_korean_words() -> None:
    html = ui.card_html(card(), 0, "demo")

    spans = re.findall(r'<span class="ff-num">([^<]+)</span>', html)
    assert "0.6%" in spans and "2" in spans and "2026-19" in spans and "2026-03-18" in spans
    assert all(re.fullmatch(r"\d[\d.,\-]*%?", x) for x in spans)  # 한글이 섞이지 않는다


def test_number_wrapping_keeps_escaping_intact() -> None:
    html = ui.card_html(card(rules=[rule(limit="<b>5</b>%")]), 0, "demo")

    assert "<b>" not in html and "&lt;b&gt;" in html and '<span class="ff-num">5</span>' in html
