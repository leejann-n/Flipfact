"""규칙 엔진 테스트. 실제 성분표 문구 대신 같은 패턴의 가짜 예시와 작은 가짜 마스터 DB를 쓴다."""

import sqlite3

import pytest

from flipfact.eval.normalize_candidates import MasterIndex
from flipfact.eval.normalize_rules import NameKeyTable, apply_rules


@pytest.fixture
def table(tmp_path) -> NameKeyTable:
    db = tmp_path / "master.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("create table ingredients (id text, name_ko text, name_inci text)")
    conn.execute("create table ingredient_aliases (ingredient_id text, alias text)")
    conn.executemany(
        "insert into ingredients values (?, ?, ?)",
        [
            ("ing_water", "정제수", "Water"),
            ("ing_ti", "티타늄디옥사이드", "Titanium Dioxide,CI 77891"),
            ("ing_pib", "폴리아이소부텐", "Polyisobutene"),
            ("ing_cam", "캐모마일꽃오일", "Anthemis Nobilis Flower Oil"),
            ("ing_mat", "마트리카리아꽃오일", "Chamomilla Recutita (Matricaria) Flower Oil"),
            ("ing_x1", "가나다 라", "Gana One"),
            ("ing_x2", "가나다라", "Gana Two"),
            ("ing_s1", "공유하나", "Shared Inci,Only One"),
            ("ing_s2", "공유둘", "Shared Inci"),
        ],
    )
    conn.execute("insert into ingredient_aliases values ('ing_mat', '캐모마일꽃오일')")
    conn.commit()
    conn.close()
    return NameKeyTable(MasterIndex(db))


@pytest.mark.parametrize(
    "text, rule",
    [
        ("[1 가짜색] 폴리아이소부텐", "R1_color_mark"),
        ("정제수  [2 다른색] 폴리아이소부텐", "R1_color_mark"),
        ("Parfum. [AB-0001234]", "R2_product_code"),
        ("Sodium Benzoate*. (*각주). pH: 5,5.", "R2_ph_note"),
        ("리모넨*가짜 각주 문구가 붙음", "R2_star_footnote"),
        ("가짜성분제 2제: 정제수", "R2_set_label"),
        ("가짜성분 10ppm 함유정제수", "R2_content_note"),
        ("가짜 : 가짜추출물", "R2_colon_note"),
        ("향료(가짜향 1%)", "R2_paren_note"),
    ],
)
def test_parse_error_rules_fire(table, text, rule) -> None:
    outcome = apply_rules(text, table)
    assert outcome.status == "decided"
    assert outcome.kind == "parse_error"
    assert rule in {h.rule for h in outcome.hits}


@pytest.mark.parametrize(
    "text", ["정제수.", "정제수*", "홍차추출물(4,762 ppm)", ": 정제수", "정제수 (nano)"]
)
def test_punctuation_and_attribute_only_are_not_parse_errors(table, text) -> None:
    assert not any(h.kind == "parse_error" for h in apply_rules(text, table).hits)


def test_ci_number_in_parens_resolves_to_the_same_ingredient(table) -> None:
    outcome = apply_rules("티타늄디옥사이드 (CI 77891)", table)
    assert (outcome.status, outcome.kind, outcome.ingredient_ids) == (
        "decided",
        "ingredient",
        ("ing_ti",),
    )


def test_inci_in_parens_resolves_but_foreign_parens_do_not(table) -> None:
    assert apply_rules("폴리아이소부텐 (Polyisobutene)", table).ingredient_ids == ("ing_pib",)
    assert (
        apply_rules("폴리아이소부텐 (Water)", table).status == "abstain"
    )  # 다른 성분의 INCI는 단서가 아니다


def test_name_key_equal_ignores_spacing_and_punctuation(table) -> None:
    outcome = apply_rules(": 정제수", table)
    assert (outcome.status, outcome.ingredient_ids) == ("decided", ("ing_water",))


def test_name_match_wins_over_alias_match(table) -> None:
    """표준명이 같은 항목만 본다. 같은 키가 다른 항목의 동의어여도 표준명 쪽이 정답이다."""
    assert apply_rules("캐모마일꽃오일", table).ingredient_ids == ("ing_cam",)


def test_colliding_standard_name_keys_are_not_decided(table) -> None:
    assert (
        apply_rules("가나다라", table).status == "abstain"
    )  # '가나다 라'와 '가나다라'의 키가 같다


def test_unknown_text_abstains_and_never_guesses(table) -> None:
    assert apply_rules("citrus aurantium peel oil", table).status == "abstain"
    assert apply_rules("BLACK TEA PEPTIDE ACTIVATORTM", table).status == "abstain"


def test_conflicting_rules_are_reported_not_resolved(tmp_path) -> None:
    # 마스터 표준명에 콜론이 있으면 R4(성분)와 R2(설명 붙음)가 동시에 맞는다.
    # 규칙은 고르지 않고 충돌로 보고한다.
    db = tmp_path / "m.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("create table ingredients (id text, name_ko text, name_inci text)")
    conn.execute("create table ingredient_aliases (ingredient_id text, alias text)")
    conn.execute("insert into ingredients values ('ing_c', '가짜 : 이름', 'Fake Name')")
    conn.commit()
    conn.close()
    outcome = apply_rules("가짜 : 이름", NameKeyTable(MasterIndex(db)))
    assert outcome.status == "conflict"
    assert {h.kind for h in outcome.hits} == {"ingredient", "parse_error"}


def test_engine_does_not_share_code_with_the_matchers() -> None:
    import flipfact.eval.normalize_rules as module

    source = open(module.__file__, encoding="utf-8").read()
    for forbidden in ("flipfact.normalize", "rapidfuzz", "flipfact.clients", "flipfact.agent"):
        assert f"import {forbidden}" not in source and f"from {forbidden}" not in source


def test_r5_decides_when_the_inci_key_belongs_to_exactly_one_ingredient(table) -> None:
    outcome = apply_rules("Only  ONE", table)
    assert (outcome.status, outcome.ingredient_ids) == ("decided", ("ing_s1",))
    assert [h.rule for h in outcome.hits] == ["R5_inci_key_equal"]


def test_r5_abstains_when_the_inci_is_shared_by_several_ingredients(table) -> None:
    assert apply_rules("Shared Inci", table).status == "abstain"


def test_r5_does_not_use_aliases_or_partial_matches(table) -> None:
    assert apply_rules("Anthemis Nobilis", table).status == "abstain"
