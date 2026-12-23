"""라벨·카드·도장 HTML 조립. 입력은 이스케이프하고, 마크다운에 섞여도 깨지지 않아야 한다."""

import re
from pathlib import Path

import pytest

from flipfact import config
from flipfact.demo.examples import load_examples
from flipfact.ui import html as ui
from flipfact.ui.view import (
    CardView,
    LabelToken,
    RuleView,
    SummaryView,
    build_report_view,
    summary_items,
    summary_line,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = {e.id: e for e in load_examples(ROOT / config.DEMO_DIR / "examples")}


def plain(html: str) -> str:
    """태그를 떼고 글자만 본다(숫자를 고정폭 span으로 감싸도 글자는 그대로여야 한다)."""
    return re.sub(r"<[^>]+>", "", html)


def rule(**over) -> RuleView:  # type: ignore[no-untyped-def]
    base = dict(
        kind="제한",
        conditional=False,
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
        stamp=over.get("stamp", "limit"),
        stamp_word=over.get("stamp_word", "사용한도 0.6%"),
        rules=over.get("rules", [rule()]),
    )


def test_card_has_a_front_with_the_name_and_a_back_with_annex_limit_and_source() -> None:
    html = ui.card_html(card(), 0, "demo")

    front, back = html.split('class="ff-face ff-back"')
    assert "소르빅애씨드" in front and "사용한도" in plain(front)
    assert "별표 2(보존제)" in plain(back) and "소르빅애씨드로서 0.6%" in plain(back)
    assert 'href="https://www.law.go.kr/example"' in back and "R1" in back
    assert "식품의약품안전처고시 제2026-19호" in plain(back)


STAMPS = (
    ("prohibited", "금지"),
    ("conditional", "조건부 금지"),
    ("limit", "사용한도 1.0%"),
)


def stamp_text(html: str) -> str:
    return plain(re.search(r'<span class="ff-stamp [^"]*">(.*?)</span>', html).group(1))  # type: ignore[union-attr]


def test_the_stamp_is_the_regulation_kind_in_words_and_its_class_follows_the_kind() -> None:
    for kind, word in STAMPS:
        html = ui.card_html(card(stamp=kind, stamp_word=word), 0, "demo")

        assert f'class="ff-stamp ff-stamp-{kind}"' in html
        assert stamp_text(html) == word
        assert f"ff-card-{kind}" in html


def test_the_stamp_never_says_the_matching_certainty() -> None:
    """도장에 확정·가능이 들어가면 "위험 확정"처럼 읽힌다. 확실성은 도장 밖 작은 글자다."""
    for kind, word in STAMPS:
        for status in ("confirmed", "conditional", "possible"):
            html = ui.card_html(card(status=status, stamp=kind, stamp_word=word), 0, "demo")

            assert "확정" not in stamp_text(html) and "가능" not in stamp_text(html)
            assert "ff-stamp-confirmed" not in html and "ff-stamp-possible" not in html


def test_the_certainty_is_small_text_inside_the_card_on_both_faces() -> None:
    for status, word in (("confirmed", "확정"), ("conditional", "조건부"), ("possible", "가능")):
        html = ui.card_html(card(status=status), 0, "demo")

        front, back = html.split('class="ff-face ff-back"')
        chip = f'<span class="ff-chip">{word}</span>'
        assert chip in front and chip in back
        assert "매칭 확실성" in plain(front)


def test_the_front_lines_show_the_item_name_and_the_condition_from_the_rule_data() -> None:
    limonene = rule(
        kind="금지",
        conditional=True,
        label="별표 1",
        name="과산화물가가 20mmol/L을 초과하는 d-리모넨",
        limit=None,
        condition_text="과산화물가가 20mmol/L을 초과하는 d-리모넨",
    )
    html = ui.card_html(
        card(
            token="리모넨",
            status="conditional",
            stamp="conditional",
            stamp_word="조건부 금지",
            rules=[limonene],
        ),
        0,
        "demo",
    )

    front = html.split('class="ff-face ff-back"')[0]
    assert "별표 1 · 과산화물가가 " in plain(front) and "d-리모넨" in plain(front)
    assert plain(front).count("별표 1") == 1  # "금지 · 별표 1"이 두 번 나오던 것을 고쳤다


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
        LabelToken(
            text="메탄올", kind="confirmed", card_index=0, stamp="prohibited", stamp_word="금지"
        ),
        LabelToken(
            text="리모넨",
            kind="conditional",
            card_index=1,
            stamp="conditional",
            stamp_word="조건부 금지",
        ),
        LabelToken(text="폴리소베이트", kind="unchecked", card_index=None),
    ]

    html = ui.label_html(tokens, "demo")

    assert 'id="demo-label"' in html
    assert (
        '<a class="ff-hl" href="#demo-card-0">메탄올<sup class="ff-sup-prohibited">금지</sup></a>'
        in html
    )
    assert (
        '<a class="ff-hl" href="#demo-card-1">리모넨'
        '<sup class="ff-sup-conditional">조건부 금지</sup></a>' in html
    )
    assert '<span class="ff-unchecked">폴리소베이트<sup>검사 못함</sup></span>' in html
    assert "정제수" in html and "ff-hl" not in html.split("정제수")[0].split("메탄올")[-1]
    assert "형광펜" in html  # 범례: 무엇을 뜻하는지 글로 적는다


def test_label_keeps_the_comma_separated_reading_order() -> None:
    tokens = [LabelToken(text=t, kind="plain", card_index=None) for t in ("가", "나", "다")]

    body = ui.label_html(tokens, "demo")

    assert body.index("가") < body.index("나") < body.index("다")
    assert "가, 나, 다" in plain(body)


@pytest.mark.parametrize("example", ["basic", "transparency", "profile"])
def test_generated_html_is_safe_inside_markdown(example: str) -> None:
    """빈 줄은 마크다운 HTML 블록을 끊고, 네 칸 들여쓰기는 코드 블록이 된다."""
    view = build_report_view(EXAMPLES[example].report)
    parts = [ui.label_html(view.label, "demo"), ui.summary_html(view.summary)]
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


# --- 라벨: 형광펜 하나, 성분은 한 덩어리로 줄바꿈 -------------------------------------------------


def test_the_highlight_is_one_class_whatever_the_verdict() -> None:
    tokens = [
        LabelToken(
            text="가", kind="confirmed", card_index=0, stamp="prohibited", stamp_word="금지"
        ),
        LabelToken(
            text="나",
            kind="conditional",
            card_index=1,
            stamp="conditional",
            stamp_word="조건부 금지",
        ),
        LabelToken(
            text="다", kind="possible", card_index=2, stamp="limit", stamp_word="사용한도 1.0%"
        ),
    ]

    html = ui.label_html(tokens, "demo")

    assert html.count('class="ff-hl"') == 3
    assert "ff-hl-" not in html


def test_the_small_text_beside_the_highlight_is_the_regulation_kind_not_the_certainty() -> None:
    token = LabelToken(
        text="가", kind="possible", card_index=0, stamp="limit", stamp_word="사용한도 1.0%"
    )

    html = ui.label_html([token], "demo")

    assert "<sup" in html and "사용한도" in plain(html)
    assert "가능" not in plain(html).replace("확인", "")  # 확실성 글자(가능)는 라벨에 없다
    assert "ff-sup-limit" in html and "ff-sup-prohibited" not in html


def test_every_ingredient_is_one_unbreakable_chunk_with_its_comma() -> None:
    tokens = [LabelToken(text=t, kind="plain", card_index=None) for t in ("가", "나", "다")]

    html = ui.label_html(tokens, "demo")

    assert html.count('class="ff-ing"') == 3
    assert (
        '<span class="ff-ing">가,</span> <span class="ff-ing">나,</span> '
        '<span class="ff-ing">다</span>' in html
    )


def test_highlighted_and_unchecked_ingredients_are_chunks_too() -> None:
    tokens = [
        LabelToken(
            text="가", kind="confirmed", card_index=0, stamp="prohibited", stamp_word="금지"
        ),
        LabelToken(text="나", kind="unchecked", card_index=None),
    ]

    html = ui.label_html(tokens, "demo")

    assert html.count('class="ff-ing"') == 2
    assert re.search(r'<span class="ff-ing"><a class="ff-hl".*?</a>,</span>', html)
    assert re.search(r'<span class="ff-ing"><span class="ff-unchecked">.*?</span></span>', html)


def _summary(**over: int):  # type: ignore[no-untyped-def]
    counts = dict(
        total=8, limit=2, conditional=1, prohibited=0, no_hit=5, unchecked=0, out_of_scope=0,
        needs_check=0,
    )  # fmt: skip
    counts.update(over)
    return SummaryView(**counts, items=summary_items(**counts), line=summary_line(**counts))


_CHIP = re.compile(
    r'<span class="ff-count ([^"]*)"><span class="ff-count-label">([^<]*)</span>'
    r'<span class="ff-count-num ff-num">(\d+)</span></span>'
)


def test_each_count_is_a_small_box_with_its_label_and_a_monospace_number() -> None:
    html = ui.summary_html(_summary())

    assert [(label, int(n)) for _, label, n in _CHIP.findall(html)] == [
        ("성분", 8),
        ("사용한도", 2),
        ("조건부 금지", 1),
        ("금지", 0),
        ("규정 해당 없음", 5),
        ("검사 못함", 0),
    ]


def test_zero_counts_are_marked_so_they_can_be_faded() -> None:
    chips = {label: cls.split() for cls, label, _ in _CHIP.findall(ui.summary_html(_summary()))}

    assert "ff-count-zero" in chips["금지"] and "ff-count-zero" in chips["검사 못함"]
    assert "ff-count-zero" not in chips["사용한도"] and "ff-count-zero" not in chips["성분"]


def test_each_chip_carries_its_kind_so_the_number_can_use_the_stamp_color() -> None:
    chips = {label: cls.split() for cls, label, _ in _CHIP.findall(ui.summary_html(_summary()))}

    assert "ff-count-limit" in chips["사용한도"]
    assert "ff-count-conditional" in chips["조건부 금지"]
    assert "ff-count-prohibited" in chips["금지"]


def test_out_of_scope_and_needs_check_chips_appear_only_when_there_are_some() -> None:
    assert "범위 밖" not in ui.summary_html(_summary()) and "확인 필요" not in ui.summary_html(
        _summary()
    )
    html = ui.summary_html(_summary(out_of_scope=2, needs_check=1))

    labels = [label for _, label, _ in _CHIP.findall(html)]
    assert labels[-2:] == ["범위 밖", "확인 필요"]


def test_the_chip_group_reads_as_the_old_sentence_for_screen_readers() -> None:
    summary = _summary()
    html = ui.summary_html(summary)

    assert 'role="group"' in html and f'aria-label="{summary.line}"' in html


def test_a_limit_card_never_uses_the_prohibited_or_conditional_classes() -> None:
    html = ui.card_html(card(stamp="limit", stamp_word="사용한도 1.0%"), 0, "demo")
    label = ui.label_html(
        [
            LabelToken(
                text="가", kind="confirmed", card_index=0, stamp="limit", stamp_word="사용한도 1.0%"
            )
        ],
        "demo",
    )

    for text in (html, label):
        assert "prohibited" not in text and "conditional" not in text


def test_hyphenated_names_are_one_unbreakable_chunk() -> None:
    """브라우저는 하이픈 뒤에서 줄을 바꾼다. "d-/리모넨"처럼 성분 이름이 끊기지 않게 묶는다."""
    limonene = rule(
        kind="금지",
        conditional=True,
        label="별표 1",
        name="과산화물가가 20mmol/L을 초과하는 d-리모넨",
        limit=None,
        condition_text=None,
    )

    html = ui.card_html(card(rules=[limonene]), 0, "demo")

    assert '<span class="ff-nb">d-리모넨</span>' in html
    assert plain(html).count("d-리모넨") >= 2  # 앞면과 뒷면 모두, 글자는 그대로다


def test_the_chunk_wrapper_keeps_escaping_and_leaves_plain_words_alone() -> None:
    html = ui.card_html(card(rules=[rule(name="<b>x-y</b> 일반 성분")]), 0, "demo")

    assert "<b>" not in html and "&lt;b&gt;" in html
    assert "일반 성분" in plain(html) and '<span class="ff-nb">일반' not in html


def test_chemical_names_that_start_with_numbers_are_one_chunk_too() -> None:
    """브라우저에서 "2,4-/헥사디에노익애씨드"가 끊겼다(휴대폰 폭). 숫자는 그대로 고정폭이다."""
    html = ui.card_html(card(rules=[rule(name="2,4-헥사디에노익애씨드 및 그 염류")]), 0, "demo")

    assert '<span class="ff-nb">' in html
    assert re.search(
        r'<span class="ff-nb"><span class="ff-num">2,4</span>-헥사디에노익애씨드</span>', html
    )
    assert "2,4-헥사디에노익애씨드 및 그 염류" in plain(html)


def test_dates_and_notice_numbers_keep_their_monospace_spans_inside_a_chunk() -> None:
    html = ui.card_html(card(), 0, "demo")

    assert re.search(r'<span class="ff-nb">[^<]*<span class="ff-num">2026-19</span>호', html)
    assert '<span class="ff-num">2026-03-18</span>' in html


# --- U5d: 짧은 도장, 작은 설명 목록 ---


def test_the_label_superscript_and_the_stamp_never_carry_the_condition_sentence() -> None:
    from flipfact.ui.view import stamp_for

    kind, word = stamp_for([rule()])
    html = ui.card_html(card(stamp=kind, stamp_word=word), 0, "demo")
    label = ui.label_html(
        [LabelToken(text="가", kind="confirmed", card_index=0, stamp=kind, stamp_word=word)],
        "demo",
    )

    assert "가사용한도 0.6%" in plain(label) and "소르빅애씨드로서" not in label
    head = html.split('class="ff-face ff-back"')[0]
    assert "소르빅애씨드로서 0.6%" in plain(head)  # 앞면의 줄에는 조건이 그대로 있다
    stamps = re.findall(r'<span class="ff-stamp ff-stamp-limit">(.*?)</span>(?=</div>)', html)
    assert [plain(s) for s in stamps] == ["사용한도 0.6%", "사용한도 0.6%"]  # 앞면·뒷면 도장


def test_the_focus_list_is_one_compact_block_and_escapes_its_text() -> None:
    html = ui.focus_html(["별표 2 <사용한도>", "조건부 금지"])

    assert "\n" not in html and html.startswith('<div class="ff-focus">')
    assert "이 예시가 보여 주는 것" in plain(html)
    assert re.findall(r"<li>(.*?)</li>", html) == ["별표 2 &lt;사용한도&gt;", "조건부 금지"]


def test_the_focus_list_has_no_items_no_block() -> None:
    assert ui.focus_html([]) == ""


def _limit_token(text: str, *, condition: bool) -> LabelToken:
    return LabelToken(
        text=text,
        kind="confirmed",
        card_index=0,
        stamp="limit",
        stamp_word="사용한도 0.6%",
        stamp_condition=condition,
    )


def test_a_limit_with_a_condition_gets_an_asterisk_after_the_short_value() -> None:
    html = ui.label_html([_limit_token("소르빅애씨드", condition=True)], "demo")

    assert 'class="ff-sup-limit">사용한도 <span class="ff-num">0.6%</span>*</sup>' in html


def test_a_limit_without_a_condition_has_no_asterisk() -> None:
    html = ui.label_html([_limit_token("토코페롤", condition=False)], "demo")

    assert "*" not in html


def test_the_legend_explains_the_asterisk_only_when_the_label_shows_one() -> None:
    with_star = ui.label_html([_limit_token("소르빅애씨드", condition=True)], "demo")
    without = ui.label_html([_limit_token("토코페롤", condition=False)], "demo")

    assert "* 한도에 덧붙은 설명이 있음, 카드에서 확인" in plain(with_star)
    assert "덧붙은 설명" not in plain(without)
    assert "형광펜 = " in plain(with_star)  # 기존 범례는 그대로


def test_the_asterisk_is_not_added_to_the_card_stamp_or_the_prohibition_labels() -> None:
    """별표는 라벨 위첨자에만. 카드 안에는 조건 문장이 그대로 있다."""
    html = ui.card_html(card(stamp_word="사용한도 0.6%"), 0, "demo")

    assert "*" not in html
