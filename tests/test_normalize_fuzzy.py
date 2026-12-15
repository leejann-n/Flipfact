import sqlite3

import pytest

from flipfact.normalize.exact import ExactMatcher
from flipfact.normalize.fuzzy import SCORERS, FuzzyMatcher
from flipfact.normalize.master import MasterTable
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
            ("ing_nia", "나이아신아마이드", "Niacinamide"),
            ("ing_hya", "소듐하이알루로네이트", "Sodium Hyaluronate"),
            ("ing_hya2", "소듐하이알루로네이트크로스폴리머", "Sodium Hyaluronate Crosspolymer"),
            ("ing_glyc", "글리세린", "Glycerin"),
            ("ing_a", "에틸헥실글리세린", "Ethylhexylglycerin"),
            ("ing_b", "에틸헥실글리세롤", "Ethylhexylglycerol"),
        ],
    )
    conn.commit()
    conn.close()
    return MasterTable(db)


def test_one_syllable_typo_is_matched_with_a_high_score(master) -> None:
    result = FuzzyMatcher(master, threshold=80).match("나이아신아마이이드")
    assert result is not None
    assert (result.ingredient_id, result.stage) == ("ing_nia", "fuzzy")
    assert 0.8 <= result.score < 1.0


def test_vowel_typo_is_cheaper_with_jamo_scoring_than_syllable_scoring(master) -> None:
    """모음 하나(ㅔ↔ㅐ)가 틀리면 자모 방식은 점수가 덜 깎인다."""
    syllable = FuzzyMatcher(master, scorer="ratio", threshold=0).candidates("애틸헥실글리세린")
    jamo = FuzzyMatcher(master, scorer="ratio_jamo", threshold=0).candidates("애틸헥실글리세린")
    assert jamo[0][1] > syllable[0][1]


def test_text_below_threshold_is_not_matched(master) -> None:
    assert FuzzyMatcher(master, threshold=80).match("전혀다른이름의문자열") is None
    assert FuzzyMatcher(master, threshold=80).match("Xqzv Wpl") is None


def test_very_short_keys_are_never_fuzzy_matched(master) -> None:
    assert FuzzyMatcher(master, threshold=0).match("물") is None


def test_close_runner_up_of_another_ingredient_makes_it_uncertain(master) -> None:
    result = FuzzyMatcher(master, threshold=80).match("에틸헥실글리세")
    assert result is not None
    assert result.is_uncertain
    assert {result.ingredient_id, *result.alternative_ids} >= {"ing_a", "ing_b"}


def test_score_near_the_threshold_is_flagged_uncertain(master) -> None:
    result = FuzzyMatcher(master, threshold=80).match("나이아신아마이이드")
    low = FuzzyMatcher(master, threshold=95).match("나이아신아마이이드")
    assert low is None  # 임계값을 올리면 같은 입력이 탈락한다
    assert result is not None and result.is_uncertain == (result.score * 100 < 84)


def test_exact_stage_wins_and_fuzzy_only_sees_the_rest(master) -> None:
    pipeline = NormalizationPipeline([ExactMatcher(master), FuzzyMatcher(master, threshold=80)])
    assert pipeline.match("글리세린").stage == "exact"
    assert pipeline.match("글리세닌").stage == "fuzzy"


def test_unknown_scorer_is_an_error(master) -> None:
    with pytest.raises(ValueError, match="점수 방식"):
        FuzzyMatcher(master, scorer="nope")
    assert {"ratio", "ratio_jamo", "jaro_winkler", "wratio"} == set(SCORERS)
