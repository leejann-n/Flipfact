"""알레르기 평가셋의 성분 풀·분할 테스트."""

import sqlite3
from pathlib import Path

import pytest

from flipfact.eval.allergy_master import AllergyMaster
from flipfact.eval.allergy_split import build_split, read_split, write_split


@pytest.fixture
def master(tmp_path: Path) -> AllergyMaster:
    path = tmp_path / "m.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        create table ingredients (id text, name_ko text, name_inci text, cas_raw text);
        create table ingredient_aliases (ingredient_id text, alias text);
        create table ingredient_cas (ingredient_id text, cas_no text);
        insert into ingredients values
          ('a', '페녹시에탄올', 'Phenoxyethanol', null),
          ('b', '녹차추출물', 'Camellia Sinensis Leaf Extract', null),
          ('c', '홍차추출물', 'Camellia Sinensis Leaf Extract', null),
          ('d', '향료', 'Fragrance', null),
          ('e', '글리세린', 'Glycerin', null),
          ('f', '토코페롤', 'Tocopherol', null);
        """
    )
    conn.commit()
    conn.close()
    return AllergyMaster(path)


LABEL_ROWS = [
    {"kind": "ingredient", "ingredient_ids": i}
    for i in ("a", "b", "c", "d", "e", "f", "a")  # 같은 성분이 여러 제품에 나와도 한 번만
] + [
    {"kind": "parse_error", "ingredient_ids": ""},
    {"kind": "not_in_master", "ingredient_ids": ""},
]


def test_pool_excludes_ambiguous_records_and_group_names_with_reasons(
    master: AllergyMaster,
) -> None:
    split = build_split(LABEL_ROWS, master, seed=1, test_fraction=0.5, group_names=("향료",))
    assert split.excluded == {"b": "ambiguous", "c": "ambiguous", "d": "group_name"}
    assert set(split.dev) | set(split.test) == {"a", "e", "f"}
    assert not set(split.dev) & set(split.test)


def test_split_file_roundtrip_keeps_everything(master: AllergyMaster, tmp_path: Path) -> None:
    split = build_split(LABEL_ROWS, master, seed=7, test_fraction=0.5, group_names=("향료",))
    path = tmp_path / "split.json"
    write_split(path, split)
    assert read_split(path) == split
