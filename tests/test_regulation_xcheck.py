"""별표 <-> API 교차 대조 테스트 (작은 합성 입력)."""

import sqlite3
from pathlib import Path

import pytest

from flipfact.eval.regulation_xcheck import (
    ENGLISH,
    UNMATCHED,
    ApiRecord,
    RuleRecord,
    adjusted_rate,
    classification_agreement,
    containment_candidates,
    cross_check,
    draw_residual_sample,
    load_inputs,
)


def rule(rule_id: str, annex: int, *names: str) -> RuleRecord:
    return RuleRecord(id=rule_id, annex=annex, category="", names=list(names))


def api(api_id: str, name: str, *, kp: bool = False, kl: bool = False, en=()) -> ApiRecord:  # type: ignore[no-untyped-def]
    return ApiRecord(
        id=api_id, name_ko=name, names_en=list(en), korea_prohibited=kp, korea_limited=kl
    )


RULES = [
    rule("r1", 1, "메칠렌글라이콜"),
    rule("r2", 1, "스파르테인 및 그 염류", "스파르테인"),
    rule("r3", 2, "Chloroxylenol"),
    rule("r4", 1, "별표에만있는물질"),
]
APIS = [
    api("a1", "메틸렌글라이콜", kp=True),
    api("a2", "스파르테인설페이트", kp=True),  # 별표의 화학물질명과 달라 일치하지 않는다
    api("a3", "클로로자이레놀", kl=True, en=["Chloroxylenol"]),
    api("a4", "API에만있는물질", kp=True),
    api("a5", "별표에만있는물질"),  # 한국 표시가 없는 API 항목
]


def test_each_item_is_linked_at_the_first_matching_level() -> None:
    result = cross_check(RULES, APIS)

    by_rule = {link.id: link for link in result.rule_to_api.links}
    assert (by_rule["r1"].level, by_rule["r1"].counterparts) == ("VARIANT", ["a1"])
    assert by_rule["r3"].level == "VARIANT" or by_rule["r3"].level == ENGLISH
    assert by_rule["r4"].level == "EXACT"  # API 전체에서는 한국 표시 없는 a5와 일치


def test_korea_flag_changes_the_search_scope() -> None:
    result = cross_check(RULES, APIS)

    assert {link.id: link.level for link in result.rule_to_api_korea.links}["r4"] == UNMATCHED
    assert result.rule_to_api.matched() > result.rule_to_api_korea.matched()


def test_api_to_rule_only_counts_korea_flagged_entries() -> None:
    result = cross_check(RULES, APIS)

    ids = {link.id for link in result.api_korea_to_rule.links}
    assert ids == {"a1", "a2", "a3", "a4"}
    assert result.api_korea_to_rule.unmatched_ids() == ["a2", "a4"]
    assert 0 < result.api_korea_to_rule.rate() < 1


def test_english_name_matches_when_korean_names_differ() -> None:
    result = cross_check(
        [rule("r3", 2, "Chloroxylenol")],
        [api("a3", "클로로자이레놀", kl=True, en=["Chloroxylenol"])],
    )

    assert result.api_korea_to_rule.links[0].level == ENGLISH


def test_counts_sum_to_total() -> None:
    result = cross_check(RULES, APIS)

    for direction in (result.rule_to_api, result.rule_to_api_korea, result.api_korea_to_rule):
        assert sum(direction.counts().values()) == len(direction.links)


def test_classification_agreement_compares_prohibited_vs_limited() -> None:
    rules = [rule("r1", 1, "가나다"), rule("r2", 2, "라마바"), rule("r3", 1, "사아자")]
    apis = [api("a1", "가나다", kp=True), api("a2", "라마바", kp=True), api("a3", "사아자")]

    counted = classification_agreement(rules, apis, cross_check(rules, apis))

    assert counted == {"일치": 1, "반대 방향만": 1, "API에 한국 표시 없음": 1}


def test_load_inputs_reads_the_build_db_schema(tmp_path: Path) -> None:
    db = tmp_path / "t.sqlite"
    with sqlite3.connect(db) as conn:
        conn.executescript(
            """
            CREATE TABLE regulation_rules (id TEXT, annex INTEGER, category TEXT, name TEXT);
            CREATE TABLE regulation_rule_names (rule_id TEXT, kind TEXT, name TEXT);
            CREATE TABLE regulation_api_entries (id TEXT, name_ko TEXT, names_en TEXT,
                korea_prohibited INTEGER, korea_limited INTEGER);
            INSERT INTO regulation_rules VALUES ('r1', 1, '', '가나다 및 그 염류');
            INSERT INTO regulation_rule_names VALUES ('r1', 'chemical_name', '가나다');
            INSERT INTO regulation_api_entries VALUES ('a1', '가나다', '["Ganada"]', 1, 0);
            """
        )

    rules, apis = load_inputs(db)

    assert rules[0].names == ["가나다 및 그 염류", "가나다"]
    assert apis[0].korea_prohibited and apis[0].names_en == ["Ganada"]


def test_residual_sample_is_seeded_sorted_and_independent_per_label() -> None:
    ids = [f"x{i:03d}" for i in range(100)]

    first = draw_residual_sample(ids, 10, 1, "a")

    assert first == draw_residual_sample(list(reversed(ids)), 10, 1, "a")
    assert first == sorted(first) and len(set(first)) == 10
    assert first != draw_residual_sample(ids, 10, 1, "b")
    assert first != draw_residual_sample(ids, 10, 2, "a")
    with pytest.raises(ValueError, match="모집단"):
        draw_residual_sample(ids[:5], 10, 1, "a")


def test_containment_finds_a_synonym_inside_parentheses() -> None:
    pool = [
        ("r1", "1-메톡시-2,5-디아미노벤젠(2,5-디아미노아니솔) 및 그 염류"),
        ("r2", "전혀다른물질"),
    ]

    assert containment_candidates("2,5-다이아미노아니솔", pool) == [pool[0][1]]
    assert containment_candidates("납", pool) == []  # 너무 짧은 이름은 찾지 않는다


def test_adjusted_rate_adds_the_estimated_share_of_items_that_do_have_a_counterpart() -> None:
    causes = ["표기 차이"] * 6 + ["군 표기"] * 2 + ["상대 출처에 없음"] * 2

    result = adjusted_rate(total=100, matched=60, causes=causes)

    assert result.automatic == 0.6
    assert result.corresponding_share == 0.8
    assert result.adjusted == pytest.approx((60 + 40 * 0.8) / 100)
    assert result.adjusted_low < result.adjusted < result.adjusted_high <= 1.0


def test_adjusted_rate_equals_automatic_when_nothing_has_a_counterpart() -> None:
    result = adjusted_rate(total=10, matched=4, causes=["상대 출처에 없음"] * 5)

    assert result.adjusted == result.automatic == 0.4
