import sqlite3

import pytest

from flipfact.normalize.exact import ExactMatcher
from flipfact.normalize.keys import normalize_key
from flipfact.normalize.master import MasterTable, split_inci
from flipfact.normalize.pipeline import NormalizationPipeline


@pytest.fixture
def master(tmp_path) -> MasterTable:
    db = tmp_path / "m.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("create table ingredients (id text, name_ko text, name_inci text)")
    conn.execute("create table ingredient_aliases (ingredient_id text, alias text)")
    conn.executemany(
        "insert into ingredients values (?, ?, ?)",
        [
            ("ing_water", "정제수", "Water,Aqua,Eau"),
            ("ing_soda", "탄산수", "Water"),
            ("ing_glyc", "글리세린", "Glycerin"),
            ("ing_hex", "1,2-헥산다이올", "1,2-Hexanediol"),
            ("ing_cam", "캐모마일꽃오일", "Anthemis Nobilis Flower Oil"),
            ("ing_mat", "마트리카리아꽃오일", "Chamomilla Recutita (Matricaria) Flower Oil"),
            ("ing_toc", "토코페롤", "Tocopherol"),
            ("ing_atoc", "α-토코페롤", "Alpha-Tocopherol"),
        ],
    )
    conn.execute("insert into ingredient_aliases values ('ing_mat', '캐모마일꽃오일')")
    conn.execute("insert into ingredient_aliases values ('ing_glyc', '글리세롤')")
    conn.commit()
    conn.close()
    return MasterTable(db)


def test_key_ignores_case_spacing_hyphens_and_punctuation() -> None:
    assert normalize_key("Sodium  Hyaluronate.") == normalize_key("sodium-hyaluronate")
    assert normalize_key("PEG‐40 Hydrogenated–Castor Oil") == "peg40hydrogenatedcastoroil"
    assert normalize_key("ＧＬＹＣＥＲＩＮ") == "glycerin"  # 전각 → 반각


def test_key_keeps_greek_letters_so_alpha_and_plain_forms_differ() -> None:
    assert normalize_key("α-토코페롤") != normalize_key("토코페롤")


def test_inci_split_keeps_digit_commas() -> None:
    assert split_inci("1,2-Hexanediol,Water") == ["1,2-Hexanediol", "Water"]
    assert split_inci(None) == []


@pytest.mark.parametrize(
    "raw, expected_id, via",
    [
        ("정제수", "ing_water", "name"),
        (" 정 제 수 ", "ing_water", "name"),  # 띄어쓰기
        ("GLYCERIN", "ing_glyc", "inci"),  # 대소문자 + 영문 INCI
        ("글리세롤", "ing_glyc", "alias"),
        ("1,2-헥산다이올", "ing_hex", "name"),
        ("1,2 헥산 다이올", "ing_hex", "name"),
        ("Aqua", "ing_water", "inci"),
    ],
)
def test_exact_match_by_name_alias_and_inci(master, raw, expected_id, via) -> None:
    result = ExactMatcher(master).match(raw)
    assert result is not None
    assert (result.ingredient_id, result.matched_via, result.stage, result.score) == (
        expected_id,
        via,
        "exact",
        1.0,
    )
    assert not result.is_uncertain


def test_name_wins_over_alias_when_both_match(master) -> None:
    """표준명이 같은 항목이 있으면 동의어로만 같은 항목보다 앞선다."""
    result = ExactMatcher(master).match("캐모마일꽃오일")
    assert result is not None and result.ingredient_id == "ing_cam" and result.matched_via == "name"
    assert not result.is_uncertain


def test_ambiguous_inci_picks_a_stable_id_and_marks_it_uncertain(master) -> None:
    result = ExactMatcher(master).match("Water")
    assert result is not None
    assert result.ingredient_id == "ing_soda"  # 정렬한 id 중 첫 번째 (임의지만 항상 같다)
    assert result.alternative_ids == ("ing_water",)
    assert result.is_uncertain


def test_unknown_text_returns_none_and_pipeline_reports_no_match(master) -> None:
    assert ExactMatcher(master).match("없는성분") is None
    result = NormalizationPipeline([ExactMatcher(master)]).match("없는성분")
    assert (result.ingredient_id, result.stage, result.score) == (None, "none", 0.0)


def test_typo_is_not_an_exact_match(master) -> None:
    assert ExactMatcher(master).match("글리세닌") is None


def test_pipeline_tries_slash_alternatives_after_the_full_name(master) -> None:
    pipeline = NormalizationPipeline([ExactMatcher(master)])
    result = pipeline.match("없는이름/글리세린", ("없는이름", "글리세린"))
    assert result.ingredient_id == "ing_glyc"
    assert result.raw == "없는이름/글리세린"  # 원문은 그대로 남긴다
