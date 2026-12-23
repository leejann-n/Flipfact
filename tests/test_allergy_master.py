"""알레르기 평가용 마스터 로더 테스트 (정규화 모듈과 코드를 공유하지 않는다, ADR-044)."""

import sqlite3
from pathlib import Path

import pytest

from flipfact.eval.allergy_master import AllergyMaster, allergy_key, split_ids


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "m.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        create table ingredients (id text, name_ko text, name_inci text, cas_raw text);
        create table ingredient_aliases (ingredient_id text, alias text);
        create table ingredient_cas (ingredient_id text, cas_no text);
        insert into ingredients values
          ('a', '페녹시에탄올', 'Phenoxyethanol', null),
          ('b', '토코페롤', 'Tocopherol,Vitamin E', null),
          ('c', '비타민이', 'Tocopherol', null),
          ('d', '나이아신아마이드', 'Niacinamide', null),
          ('e', '니코틴아마이드', 'Niacinamide', null),
          ('f', '정제수', 'Water,Aqua', null);
        insert into ingredient_aliases values ('a', '2-페녹시에탄올');
        insert into ingredient_cas values ('d', '98-92-0'), ('e', '98-92-0'), ('a', '122-99-6');
        """
    )
    conn.commit()
    conn.close()
    return path


def test_key_ignores_case_space_and_symbols() -> None:
    assert allergy_key("Sodium  Lauryl-Sulfate") == allergy_key("sodiumlaurylsulfate")
    assert allergy_key("페녹시 에탄올") == "페녹시에탄올"


def test_strings_of_a_record_include_name_inci_and_alias(db: Path) -> None:
    master = AllergyMaster(db)
    assert set(master.strings("a")) == {"페녹시에탄올", "Phenoxyethanol", "2-페녹시에탄올"}
    # INCI는 쉼표로 나눈다
    assert set(master.strings("b")) == {"토코페롤", "Tocopherol", "Vitamin E"}


def test_literal_master_string_is_detected_before_normalization(db: Path) -> None:
    master = AllergyMaster(db)
    assert master.is_master_string("Phenoxyethanol")
    # 대소문자만 다르면 글자 그대로는 아니다
    assert not master.is_master_string("phenoxyethanol")
    assert not master.is_master_string("페녹시 에탄올")


def test_same_id_or_same_cas_means_same_ingredient(db: Path) -> None:
    master = AllergyMaster(db)
    assert master.same_ingredient("a", "a")
    assert master.same_ingredient("d", "e")  # 같은 CAS
    assert not master.same_ingredient("a", "d")


def test_ids_for_key_lists_every_record_sharing_a_name(db: Path) -> None:
    master = AllergyMaster(db)
    assert master.ids_for_key(allergy_key("Tocopherol")) == {"b", "c"}
    assert master.ids_for_key(allergy_key("없는이름")) == set()


def test_ambiguity_is_reported_for_shared_names_but_not_for_same_cas_duplicates(db: Path) -> None:
    master = AllergyMaster(db)
    # b·c는 같은 INCI를 쓰는데 CAS로 이어지지 않아 사람이 봐야 한다
    assert master.ambiguous_with("b") == {"c"}
    # d·e는 이름이 같지만(Niacinamide) CAS가 같아서 같은 성분으로 판정되므로 애매하지 않다
    assert master.ambiguous_with("d") == set()
    assert master.ambiguous_with("a") == set()


def test_split_is_deterministic_disjoint_and_complete() -> None:
    ids = [f"i{n:03d}" for n in range(50)]
    dev, test = split_ids(ids, seed=1, test_fraction=0.4)
    assert dev == split_ids(ids, seed=1, test_fraction=0.4)[0]
    assert not set(dev) & set(test)
    assert set(dev) | set(test) == set(ids)
    assert len(test) == 20
    assert dev != split_ids(ids, seed=2, test_fraction=0.4)[0]
