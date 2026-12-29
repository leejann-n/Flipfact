"""화면에 보여 줄 데이터(요약·판정 카드·AI 설명 상태·각주) 테스트. Streamlit 없이 검사한다."""

from __future__ import annotations

from pathlib import Path

import pytest

from fakes_agent import make_deps, make_retriever
from flipfact import config
from flipfact.agent.graph import EXCLUDED_NOTE_PREFIX
from flipfact.agent.models import AnalysisReport
from flipfact.demo.examples import load_examples
from flipfact.service.analysis import AnalysisService
from flipfact.service.models import AnalysisRequest, ResultEvent
from flipfact.ui.view import (
    EMPTY_CARDS_MESSAGE,
    build_report_view,
    front_line,
    has_limit_condition,
    limit_has_condition,
    stamp_for,
    summary_line,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = {e.id: e for e in load_examples(ROOT / config.DEMO_DIR / "examples")}


def view(example_id: str):  # type: ignore[no-untyped-def]
    return build_report_view(EXAMPLES[example_id].report)


def deterministic_report(tmp_path: Path, text: str) -> AnalysisReport:
    service = AnalysisService(make_deps(make_retriever(tmp_path), None))
    events = list(service.stream(AnalysisRequest(text=text, mode="deterministic")))
    result = events[-1]
    assert isinstance(result, ResultEvent)
    return result.report


# --- 요약 한 줄 ---


def _with_possible(report: AnalysisReport) -> AnalysisReport:
    """확정 성분 하나를 '가능'(불확실한 매칭)으로 바꾼 사본. 규정 종류는 그대로다."""
    tokens = list(report.analysis.tokens)
    i = next(i for i, t in enumerate(tokens) if t.check.status == "confirmed")
    check = tokens[i].check.model_copy(update={"status": "possible"})
    tokens[i] = tokens[i].model_copy(update={"check": check})
    analysis = report.analysis.model_copy(update={"tokens": tokens})
    return report.model_copy(update={"analysis": analysis})


def test_summary_line_counts_ingredients_by_regulation_kind() -> None:
    summary = view("basic").summary

    assert (summary.total, summary.limit, summary.conditional, summary.prohibited) == (8, 2, 1, 0)
    assert (summary.no_hit, summary.unchecked, summary.needs_check) == (5, 0, 0)
    assert summary.line == (
        "성분 8개 · 사용한도 2개 · 조건부 금지 1개 · 금지 0개 · 규정 해당 없음 5개 · 검사 못함 0개"
    )


def test_summary_counts_a_prohibited_ingredient_in_the_prohibited_slot(tmp_path: Path) -> None:
    summary = build_report_view(deterministic_report(tmp_path, "정제수, 메탄올")).summary

    assert (summary.prohibited, summary.conditional, summary.limit) == (1, 0, 0)
    assert "금지 1개" in summary.line and "조건부 금지 0개" in summary.line


def test_summary_counts_unchecked_ingredients() -> None:
    summary = view("transparency").summary

    assert summary.total == 10 and summary.unchecked == 3
    assert "검사 못함 3개" in summary.line


def test_summary_parts_add_up_to_the_ingredient_total_in_every_example() -> None:
    """종류별 건수를 더하면 성분 수가 된다. 범위 밖 성분이 있으면 그 수도 줄에 나온다."""
    for example_id in ("basic", "transparency", "profile"):
        s = view(example_id).summary
        parts = s.limit + s.conditional + s.prohibited + s.no_hit + s.unchecked + s.out_of_scope
        assert parts == s.total, example_id


def test_summary_mentions_out_of_scope_only_when_there_is_one() -> None:
    assert "범위 밖" not in view("basic").summary.line
    transparency = view("transparency").summary
    assert transparency.out_of_scope == 1 and "범위 밖 1개" in transparency.line


def test_summary_adds_needs_check_only_when_there_are_possible_matches() -> None:
    assert "확인 필요" not in view("basic").summary.line

    line = summary_line(
        total=6,
        limit=1,
        conditional=0,
        prohibited=1,
        no_hit=3,
        unchecked=0,
        out_of_scope=0,
        needs_check=2,
    )
    assert line == (
        "성분 6개 · 사용한도 1개 · 조건부 금지 0개 · 금지 1개 · 규정 해당 없음 3개 · 검사 못함 0개"
        " · 확인 필요 2개"
    )


def test_possible_matches_are_counted_in_their_regulation_kind_and_in_needs_check() -> None:
    report = _with_possible(EXAMPLES["basic"].report)

    summary = build_report_view(report).summary
    assert summary.needs_check == 1
    assert summary.limit + summary.conditional + summary.prohibited == 3  # 종류별 칸은 그대로
    assert summary.line.endswith(" · 확인 필요 1개")


# --- 판정 카드 ---


def test_cards_are_ordered_confirmed_then_conditional_then_possible() -> None:
    cards = view("basic").cards

    assert [c.status for c in cards] == ["confirmed", "confirmed", "conditional"]
    assert [c.token for c in cards] == ["페녹시에탄올", "토코페롤", "리모넨"]


def test_a_restricted_card_shows_annex_limit_and_the_notice_source() -> None:
    card = view("basic").cards[0]
    rule = card.rules[0]

    assert rule.kind == "제한" and rule.label == "별표 2(보존제)"
    assert rule.limit == "1.0%" and "함량" in rule.limit_note  # 함량은 전성분표로 알 수 없다는 안내
    assert rule.source_id.endswith("별표 2 보존제 #50")
    assert "제2026-19호" in rule.notice and rule.url == config.KNOWLEDGE_NOTICE_URL


def test_a_conditional_card_states_the_condition_and_that_it_cannot_be_judged() -> None:
    card = next(c for c in view("basic").cards if c.status == "conditional")
    rule = card.rules[0]

    assert rule.kind == "금지" and "과산화물가" in (rule.condition_text or "")
    assert "판단할 수 없" in card.status_note  # 조건은 전성분표로 판단할 수 없다


def test_cards_are_empty_with_the_fixed_message_when_nothing_is_flagged(tmp_path: Path) -> None:
    report = deterministic_report(tmp_path, "정제수, 글리세린")

    built = build_report_view(report)

    assert built.cards == []
    assert built.empty_cards_message == EMPTY_CARDS_MESSAGE
    assert (
        EMPTY_CARDS_MESSAGE
        == "고시 별표 1·2에 해당하는 성분을 찾지 못했습니다. 안전하다는 뜻은 아닙니다."
    )
    assert build_report_view(EXAMPLES["basic"].report).empty_cards_message is None


# --- 투명성 영역 ---


def test_transparency_lists_unchecked_with_candidates_out_of_scope_and_no_evidence() -> None:
    t = view("transparency").transparency

    assert [u.token for u in t.unchecked] == ["폴리소베이트", "판테놀액", "디메티콘크로스폴리머"]
    assert t.unchecked[1].candidates == ["판테놀"]
    assert [o.token for o in t.out_of_scope] == ["적색102호"]
    assert t.no_knowledge == ["소르빅애씨드"]
    # 규정 해당 없음: 별표에서 찾지 못한 성분. 이름을 보여 준다(안전하다는 뜻이 아니다)
    assert t.no_hit == ["정제수", "부틸렌글라이콜", "병풀추출물", "시트릭애씨드", "향료"]


# --- AI 설명 상태 ---


def test_explanation_title_shows_count_citations_and_verification() -> None:
    explanation = view("basic").explanation

    assert explanation.title == "AI 설명 8문장 · 모두 근거 연결 · 검증 통과"
    assert explanation.excluded == [] and explanation.llm_count == 8


def test_explanation_title_adds_the_count_of_sentences_needing_review() -> None:
    explanation = view("profile").explanation

    assert explanation.title == "AI 설명 5문장 · 모두 근거 연결 · 검증 통과 · 확인 필요 2건"
    assert len(explanation.excluded) == 2
    assert all(n.startswith(EXCLUDED_NOTE_PREFIX) for n in explanation.excluded)
    assert explanation.other_notes == []  # 제외 문장이 아닌 한계 문구는 따로 모은다


def test_explanation_says_so_when_there_is_no_ai_text(tmp_path: Path) -> None:
    explanation = build_report_view(deterministic_report(tmp_path, "정제수, 메탄올")).explanation

    assert explanation.llm_count == 0
    assert explanation.title == "AI 설명 없음 · 판정과 근거만 제공"


def test_the_title_does_not_claim_citations_that_are_missing() -> None:
    report = EXAMPLES["basic"].report
    broken = report.model_copy(
        update={
            "claims": [
                report.claims[0].model_copy(update={"source_ids": ["R99"]}),
                *report.claims[1:],
            ]
        }
    )

    title = build_report_view(broken).explanation.title

    assert "모두 근거 연결" not in title and "근거 연결 안 됨 1문장" in title


# --- 각주 ---


def test_footnotes_carry_evidence_text_source_and_link() -> None:
    footnotes = {f.id: f for f in view("basic").footnotes}

    assert footnotes["R1"].kind == "규정" and footnotes["R1"].url == config.KNOWLEDGE_NOTICE_URL
    assert "페녹시에탄올" in footnotes["R1"].text and "별표 2 보존제 #50" in footnotes["R1"].source
    assert footnotes["K1"].kind == "지식" and footnotes["K1"].url
    assert set(footnotes) == {e.id for e in EXAMPLES["basic"].report.evidence}


# --- 프로필·안내·하단 ---


def test_profile_notes_and_medical_notice_pass_through() -> None:
    built = view("profile")

    assert any("임신·수유" in n for n in built.profile_notes)
    assert built.disclaimer == EXAMPLES["profile"].report.disclaimer


def test_the_annex_remark_has_no_leading_dots_or_line_breaks() -> None:
    rule = view("profile").cards[0].rules[0]

    assert rule.remark and not rule.remark.startswith(".") and "\n" not in rule.remark
    assert "영유아용 제품류" in rule.remark


# --- 맨 위 전성분 라벨 (입력 토큰 → 판정·카드 대응) ---


def test_label_keeps_the_input_order_and_marks_each_token() -> None:
    label = view("transparency").label

    assert [t.text for t in label][:4] == ["정제수", "부틸렌글라이콜", "폴리소베이트", "판테놀액"]
    kinds = {t.text: t.kind for t in label}
    assert kinds["소르빅애씨드"] == "confirmed"
    assert kinds["폴리소베이트"] == "unchecked"  # 검사하지 못한 토큰은 따로 표시한다
    assert (
        kinds["정제수"] == "plain" and kinds["적색102호"] == "plain"
    )  # 판정이 없으면 표시하지 않는다


def test_label_tokens_with_a_verdict_point_at_their_own_card() -> None:
    v = view("basic")

    for token in v.label:
        if token.kind in ("confirmed", "conditional", "possible"):
            assert token.card_index is not None
            card = v.cards[token.card_index]
            assert card.token == token.text and card.status == token.kind
        else:
            assert token.card_index is None


def test_label_has_one_entry_per_ingredient() -> None:
    v = view("basic")

    assert len(v.label) == v.summary.total
    assert sum(1 for t in v.label if t.card_index is not None) == len(v.cards)


def test_duplicate_ingredients_point_at_different_cards() -> None:
    report = EXAMPLES["basic"].report
    first = report.analysis.tokens[3]  # 페녹시에탄올(확정)
    duplicated = report.model_copy(
        update={
            "analysis": report.analysis.model_copy(
                update={"tokens": [*report.analysis.tokens, first.model_copy()]}
            )
        }
    )

    v = build_report_view(duplicated)

    indexes = [t.card_index for t in v.label if t.text == first.text]
    assert len(indexes) == 2 and indexes[0] != indexes[1]


# --- 도장은 규정 종류, 확정·조건부·가능은 매칭 확실성 (U5c) ---


def test_the_stamp_is_the_regulation_kind_and_the_limit_is_in_the_stamp() -> None:
    cards = {c.token: c for c in view("basic").cards}

    assert (cards["페녹시에탄올"].stamp, cards["페녹시에탄올"].stamp_word) == (
        "limit",
        "사용한도 1.0%",
    )
    assert (cards["리모넨"].stamp, cards["리모넨"].stamp_word) == ("conditional", "조건부 금지")


def test_a_plain_prohibited_card_gets_the_prohibited_stamp() -> None:
    card = view("basic").cards[0].model_copy(deep=True)
    rules = [
        r.model_copy(update={"kind": "금지", "conditional": False, "limit": None})
        for r in card.rules
    ]

    assert stamp_for(rules) == ("prohibited", "금지")


def test_a_card_with_a_condition_only_prohibition_is_conditional_prohibited() -> None:
    rules = [
        r.model_copy(update={"kind": "금지", "conditional": True})
        for r in view("basic").cards[0].rules
    ]

    assert stamp_for(rules) == ("conditional", "조건부 금지")


def test_prohibited_wins_over_conditional_and_over_a_limit() -> None:
    base = view("basic").cards[0].rules[0]
    limit = base.model_copy(update={"kind": "제한", "conditional": False})
    conditional = base.model_copy(update={"kind": "금지", "conditional": True, "limit": None})
    prohibited = base.model_copy(update={"kind": "금지", "conditional": False, "limit": None})

    assert stamp_for([limit, conditional])[0] == "conditional"
    assert stamp_for([conditional, prohibited])[0] == "prohibited"
    assert stamp_for([limit, prohibited])[0] == "prohibited"


def test_a_limit_card_without_a_stated_limit_says_just_limit() -> None:
    base = view("basic").cards[0].rules[0]
    rule = base.model_copy(update={"kind": "제한", "conditional": False, "limit": None})

    assert stamp_for([rule]) == ("limit", "사용한도")


def test_several_distinct_limits_are_not_squeezed_into_the_stamp() -> None:
    """한도가 여럿이면 도장이 한 줄을 차지한다(프로필 예시). 값은 카드 본문에 있다."""
    base = view("basic").cards[0].rules[0]
    rules = [
        base.model_copy(update={"limit": "1.0%"}),
        base.model_copy(update={"limit": "0.5%"}),
        base.model_copy(update={"limit": "1.0%"}),
    ]

    assert stamp_for(rules) == ("limit", "사용한도")


def test_the_same_limit_repeated_is_shown_once_in_the_stamp() -> None:
    base = view("basic").cards[0].rules[0]
    rules = [base.model_copy(update={"limit": "1.0%"}), base.model_copy(update={"limit": "1.0%"})]

    assert stamp_for(rules) == ("limit", "사용한도 1.0%")


def test_the_judgement_status_is_unchanged_by_the_new_stamp() -> None:
    """내부 판정(확정·조건부·가능)과 그 한글 이름은 그대로다. 표시만 바뀌었다."""
    cards = view("basic").cards

    assert [(c.status, c.status_label) for c in cards] == [
        ("confirmed", "확정"),
        ("confirmed", "확정"),
        ("conditional", "조건부"),
    ]


def test_a_rule_view_knows_whether_it_is_conditional() -> None:
    limonene = next(c for c in view("basic").cards if c.token == "리모넨")
    phenoxy = next(c for c in view("basic").cards if c.token == "페녹시에탄올")

    assert all(r.conditional for r in limonene.rules)
    assert not any(r.conditional for r in phenoxy.rules)


def test_the_front_line_of_a_conditional_card_keeps_the_item_name_and_condition_from_the_data() -> (
    None
):
    """리모넨 카드: 별표 항목 이름이 곧 조건 문구다. 문장을 새로 만들지 않고 원문 그대로 쓴다."""
    limonene = next(c for c in view("basic").cards if c.token == "리모넨")

    names = [r.name for r in limonene.rules]
    assert names == [
        "과산화물가가 20mmol/L을 초과하는 d-리모넨",
        "과산화물가가 20mmol/L을 초과하는 dl-리모넨",
    ]
    assert [front_line(r) for r in limonene.rules] == [
        "별표 1 · 과산화물가가 20mmol/L을 초과하는 d-리모넨",
        "별표 1 · 과산화물가가 20mmol/L을 초과하는 dl-리모넨",
    ]


def test_the_front_line_of_a_limit_card_has_annex_name_and_limit() -> None:
    phenoxy = next(c for c in view("basic").cards if c.token == "페녹시에탄올")

    assert [front_line(r) for r in phenoxy.rules] == [
        "별표 2(보존제) · 페녹시에탄올 · 사용한도 1.0%"
    ]


def test_a_separate_condition_text_is_added_only_when_it_differs_from_the_name() -> None:
    base = next(c for c in view("basic").cards if c.token == "리모넨").rules[0]
    other = base.model_copy(update={"condition_text": "별표 원문 조건이 따로 있는 경우"})

    assert front_line(other) == (
        "별표 1 · 과산화물가가 20mmol/L을 초과하는 d-리모넨 — 조건: 별표 원문 조건이 따로 있는 경우"
    )
    assert front_line(base) == "별표 1 · 과산화물가가 20mmol/L을 초과하는 d-리모넨"


def test_label_tokens_carry_the_same_stamp_word_as_their_card() -> None:
    v = view("basic")

    for token in v.label:
        if token.card_index is None:
            assert token.stamp is None and token.stamp_word is None
        else:
            card = v.cards[token.card_index]
            assert (token.stamp, token.stamp_word) == (card.stamp, card.stamp_word)


def test_a_report_with_every_ingredient_in_the_annexes_has_no_no_rule_names(tmp_path: Path) -> None:
    report = deterministic_report(tmp_path, "페녹시에탄올, 메탄올")

    assert build_report_view(report).transparency.no_hit == []


def test_a_prohibition_line_never_says_usage_limit_even_if_a_limit_value_exists() -> None:
    """금지 항목에 사용한도라는 말이 붙으면 합법 한도 성분처럼 읽힌다."""
    base = next(c for c in view("basic").cards if c.token == "리모넨").rules[0]
    rule = base.model_copy(update={"limit": "1.0%"})

    assert "사용한도" not in front_line(rule)


# --- U5d: 도장·라벨 위첨자는 짧게, 긴 조건은 카드 안에만 ---


def _limit_stamp(*limits: str | None) -> str:
    base = view("basic").cards[0].rules[0]
    rules = [
        base.model_copy(update={"kind": "제한", "conditional": False, "limit": limit})
        for limit in limits
    ]
    return stamp_for(rules)[1]


def test_a_condition_sentence_in_the_limit_is_cut_down_to_the_value_in_the_stamp() -> None:
    assert _limit_stamp("소르빅애씨드로서 0.6%") == "사용한도 0.6%"


def test_a_limit_with_a_trailing_parenthetical_condition_keeps_only_the_value() -> None:
    assert _limit_stamp("0.05% / (다만, 제품의 pH는 6을 넘어야 함)") == "사용한도 0.05%"


def test_a_space_before_the_percent_sign_is_removed() -> None:
    assert _limit_stamp("산으로서 1.0 %") == "사용한도 1.0%"


def test_two_values_in_one_limit_are_not_squeezed_into_the_stamp() -> None:
    limit = "1.0% / (다만, 두발 염색용 제품류에 용제로 사용할 경우에는 10%)"

    assert _limit_stamp(limit) == "사용한도"


def test_a_limit_without_a_percent_value_says_just_limit() -> None:
    assert _limit_stamp("사용 후 씻어내는 제품에 허용") == "사용한도"


def test_one_limit_without_a_value_next_to_one_with_a_value_says_just_limit() -> None:
    """한쪽은 값이 없는데 다른 쪽 값만 도장에 올리면 전체가 그 값인 것처럼 읽힌다."""
    assert _limit_stamp("사용 후 씻어내는 제품에 허용", "0.6%") == "사용한도"


def test_different_wordings_of_the_same_value_are_one_value() -> None:
    assert _limit_stamp("소르빅애씨드로서 0.6%", "0.6%") == "사용한도 0.6%"


def test_different_values_across_rules_are_not_squeezed_into_the_stamp() -> None:
    assert _limit_stamp("소르빅애씨드로서 0.6%", "0.5%") == "사용한도"


def test_the_front_line_still_shows_the_whole_limit_sentence() -> None:
    """긴 조건은 카드 안에 남는다. 도장만 짧아진다."""
    base = view("basic").cards[0].rules[0]
    rule = base.model_copy(update={"kind": "제한", "limit": "소르빅애씨드로서 0.6%"})

    assert "소르빅애씨드로서 0.6%" in front_line(rule)


def test_label_tokens_get_the_short_limit_word_too() -> None:
    for token in view("basic").label:
        if token.stamp == "limit":
            assert len(token.stamp_word or "") <= len("사용한도 0.000%")


# --- U5d: 숫자 칩 ---


def test_summary_items_are_the_chips_in_the_same_order_as_the_line() -> None:
    summary = view("basic").summary

    assert [(i.key, i.label, i.count) for i in summary.items] == [
        ("total", "성분", 8),
        ("limit", "사용한도", 2),
        ("conditional", "조건부 금지", 1),
        ("prohibited", "금지", 0),
        ("no_hit", "규정 해당 없음", 5),
        ("unchecked", "검사 못함", 0),
    ]


def test_summary_items_add_out_of_scope_only_when_there_is_one() -> None:
    assert "out_of_scope" not in [i.key for i in view("basic").summary.items]
    transparency = view("transparency").summary

    assert ("out_of_scope", transparency.out_of_scope) in [
        (i.key, i.count) for i in transparency.items
    ]


def test_the_line_is_made_from_the_same_items() -> None:
    for example_id in ("basic", "transparency", "profile"):
        summary = view(example_id).summary
        assert summary.line == " · ".join(f"{i.label} {i.count}개" for i in summary.items)


@pytest.mark.parametrize(
    ("limit", "has_condition"),
    [
        ("1.0%", False),
        ("20%", False),
        ("1.0 %", False),
        ("1.0% / 2.0%", False),  # 값만 둘이면 조건이 아니다
        ("소르빅애씨드로서 0.6%", True),
        ("0.05% / (다만, 제품의 pH는 6을 넘어야 함)", True),
        (
            "인체세정용 제품류에 살리실릭애씨드로서 2% / 사용 후 씻어내는 제품류에 3%",
            True,
        ),
        ("사용 후 씻어내는 제품에 허용", True),
    ],
)
def test_a_limit_has_a_condition_when_it_says_more_than_a_bare_value(
    limit: str, has_condition: bool
) -> None:
    assert limit_has_condition(limit) is has_condition


def test_only_limit_cards_with_a_condition_are_marked_for_the_asterisk() -> None:
    marked = {
        c.token: c.stamp_condition
        for name in ("basic", "transparency", "profile")
        for c in view(name).cards
    }

    assert marked["페녹시에탄올"] is False  # 값만 있는 한도
    assert marked["토코페롤"] is False
    assert marked["리모넨"] is False  # 조건부 금지는 도장 글자가 조건을 말한다
    assert marked["소르빅애씨드"] is True  # "소르빅애씨드로서 0.6%"
    assert marked["살리실릭애씨드"] is True


def test_a_prohibited_card_is_never_marked_even_if_a_limit_rule_has_a_condition() -> None:
    base = view("basic").cards[0].rules[0]
    prohibited = base.model_copy(update={"kind": "금지", "conditional": False, "limit": None})
    limited = base.model_copy(update={"kind": "제한", "limit": "소르빅애씨드로서 0.6%"})

    assert has_limit_condition([prohibited, limited]) is False


def test_label_tokens_carry_the_cards_asterisk_flag() -> None:
    for name in ("basic", "transparency", "profile"):
        report = view(name)
        for token in report.label:
            if token.card_index is not None:
                assert token.stamp_condition is report.cards[token.card_index].stamp_condition
            else:
                assert token.stamp_condition is False


def test_hidden_medical_sentences_are_counted_in_the_title() -> None:
    report = EXAMPLES["basic"].report.model_copy(
        update={
            "uncertainty_notes": [
                f"{EXCLUDED_NOTE_PREFIX}: '문장' (D2)",
                "의료 관련 문장 2개를 제외했습니다",
                "다른 한계 문구",
            ]
        }
    )

    explanation = build_report_view(report).explanation

    assert explanation.title.endswith("확인 필요 3건")
    assert explanation.excluded[-1] == "의료 관련 문장 2개를 제외했습니다"
    assert explanation.other_notes == ["다른 한계 문구"]
