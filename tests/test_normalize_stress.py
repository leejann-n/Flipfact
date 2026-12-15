import random
import sqlite3

import pytest

from flipfact.eval import normalize_stress as stress
from flipfact.eval.normalize_candidates import make_key

BASES = [
    ("에칠헥실글리세린", "Ethylhexylglycerin"),
    ("다이메티콘", "Dimethicone"),
    ("트라이에탄올아민", "Triethanolamine"),
    ("나이아신아마이드", "Niacinamide"),
    ("하이드록시에틸셀룰로오스", "Hydroxyethylcellulose"),
    ("소듐하이알루로네이트", "Sodium Hyaluronate"),
    ("피이지-40하이드로제네이티드캐스터오일", "PEG-40 Hydrogenated Castor Oil"),
    ("폴리글리세릴-3다이아이소스테아레이트", "Polyglyceryl-3 Diisostearate"),
    ("카복시메틸셀룰로오스", "Carboxymethylcellulose"),
    ("알코올", "Alcohol"),
]
# 이름이 겹치지 않게 번호를 붙여 서로 다른 120개 성분을 만든다
ROWS = [
    (f"ing_{k:03d}", f"{name}{k:03d}", f"{inci} {k}") for k, (name, inci) in enumerate(BASES * 12)
]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "m.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("create table ingredients (id text, name_ko text, name_inci text)")
    conn.execute("create table ingredient_aliases (ingredient_id text, alias text)")
    conn.executemany("insert into ingredients values (?, ?, ?)", ROWS)
    conn.commit()
    conn.close()
    return path


def test_generation_is_reproducible_and_dev_and_test_bases_never_overlap(db) -> None:
    dev1, dev2 = stress.generate("dev", db, 8), stress.generate("dev", db, 8)
    test = stress.generate("test", db, 8)
    assert dev1 == dev2
    assert {c.ingredient_id for c in dev1 if c.ingredient_id}.isdisjoint(
        {c.ingredient_id for c in test if c.ingredient_id}
    )
    assert {c.split for c in dev1} == {"dev"} and {c.split for c in test} == {"test"}


def test_dev_and_test_use_different_seeds_for_the_same_perturbation() -> None:
    assert stress.STRESS_DEV_SEED != stress.STRESS_TEST_SEED


def test_every_case_answer_is_the_ingredient_it_was_made_from(db) -> None:
    by_id = {i: (name, inci) for i, name, inci in ROWS}
    for case in stress.generate("dev", db, 8):
        if case.perturbation != stress.UNRELATED:
            assert case.base_text in by_id[case.ingredient_id]


def test_control_is_the_unperturbed_name_and_typos_really_change_the_key(db) -> None:
    for case in stress.generate("dev", db, 8):
        if case.perturbation == stress.CONTROL:
            assert case.text == case.base_text
        if case.perturbation in (stress.TYPO_KO, stress.TYPO_EN, stress.LEGACY_SPELLING):
            assert make_key(case.text) != make_key(case.base_text)


def test_key_preserving_perturbations_keep_the_normalized_key(db) -> None:
    for case in stress.generate("dev", db, 8):
        if case.perturbation in (stress.CASE, stress.SPACING, stress.ENGLISH_INCI):
            assert make_key(case.text) == make_key(case.base_text)


def test_case_that_collides_with_another_ingredient_is_dropped(tmp_path) -> None:
    path = tmp_path / "m.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("create table ingredients (id text, name_ko text, name_inci text)")
    conn.execute("create table ingredient_aliases (ingredient_id text, alias text)")
    conn.executemany(
        "insert into ingredients values (?, ?, ?)",
        [("ing_a", "가나다라마", "Same Inci"), ("ing_b", "바사아자차", "SAME INCI")],
    )
    conn.commit()
    conn.close()
    assert [
        c
        for c in stress.generate("dev", path, 5) + stress.generate("test", path, 5)
        if c.perturbation in (stress.CASE, stress.ENGLISH_INCI)
    ] == []


def test_perturbation_functions_return_none_when_not_applicable() -> None:
    rng = random.Random(1)
    assert stress.hyphen("글리세린", rng) is None
    assert stress.case_change("글리세린", rng) is None
    assert stress.legacy_spelling("글리세린", rng) is None
    assert stress.typo_ko("물", rng) is None


def test_legacy_spelling_is_applied_in_both_directions() -> None:
    rng = random.Random(0)
    assert stress.legacy_spelling("에칠헥실", rng) == "에틸헥실"
    assert stress.legacy_spelling("에틸헥실", rng) == "에칠헥실"


def test_csv_round_trip(tmp_path, db) -> None:
    cases = stress.generate("dev", db, 3)
    path = stress.cases_path(tmp_path, "dev")
    stress.write_cases(path, cases)
    assert stress.read_cases(path) == cases


def test_stress_module_shares_no_code_with_the_matchers() -> None:
    source = open(stress.__file__, encoding="utf-8").read()
    for forbidden in ("flipfact.normalize", "rapidfuzz", "flipfact.clients"):
        assert f"import {forbidden}" not in source and f"from {forbidden}" not in source


def test_unrelated_cases_have_no_answer_and_never_collide_with_the_master(db) -> None:
    from flipfact.normalize.master import MasterTable

    master = MasterTable(db)
    cases = [c for c in stress.generate("dev", db, 8) if c.perturbation == stress.UNRELATED]
    assert len(cases) == 8
    for case in cases:
        assert case.ingredient_id == "" and case.base_text == ""
        assert master.lookup(make_key(case.text)) is None


def test_word_order_shuffles_words_but_keeps_the_same_words() -> None:
    rng = random.Random(3)
    shuffled = stress.word_order("Prunus Davidiana Flower Extract", rng)
    assert shuffled is not None and shuffled != "Prunus Davidiana Flower Extract"
    assert sorted(shuffled.split()) == sorted("Prunus Davidiana Flower Extract".split())
    assert stress.word_order("Glycerin", rng) is None  # 단어가 3개 미만이면 만들지 않는다
    assert stress.word_order("Sodium Hyaluronate", rng) is None
