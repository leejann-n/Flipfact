import sqlite3
from pathlib import Path

from flipfact.eval import normalize_candidates
from flipfact.eval.normalize_candidates import MasterIndex, make_key, split_inci


def build_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        create table ingredients (id text, name_ko text, name_inci text);
        create table ingredient_aliases (ingredient_id text, alias text);
        insert into ingredients values
          ('i1','정제수','Water,Aqua'),
          ('i2','탄산수','Water'),
          ('i3','1,2-헥산다이올','1,2-Hexanediol'),
          ('i4','나이아신아마이드','Niacinamide'),
          ('i5','폴리쿼터늄-22','Polyquaternium-22'),
          ('i6','폴리쿼터늄-20','Polyquaternium-20');
        insert into ingredient_aliases values ('i4','비타민B3');
        """
    )
    conn.commit()
    conn.close()


def test_make_key_ignores_case_spaces_hyphens_and_symbols() -> None:
    assert make_key("Poly quaternium-22 (nano)") == "polyquaternium22nano"
    assert make_key("1,2-헥산 다이올") == "12헥산다이올"


def test_split_inci_keeps_digit_commas() -> None:
    assert split_inci("Water,Aqua") == ["Water", "Aqua"]
    assert split_inci("1,2-Hexanediol") == ["1,2-Hexanediol"]


def test_unique_exact_name_is_high(tmp_path) -> None:
    build_db(tmp_path / "m.sqlite")
    proposal = MasterIndex(tmp_path / "m.sqlite").propose(["1,2-헥산다이올"])
    assert (proposal.proposed_id, proposal.confidence) == ("i3", "high")
    assert proposal.candidates[0].via == "exact_name"


def test_alias_and_inci_matches_are_high_with_their_route(tmp_path) -> None:
    build_db(tmp_path / "m.sqlite")
    index = MasterIndex(tmp_path / "m.sqlite")
    assert index.propose(["비타민 B3"]).candidates[0].via == "exact_alias"
    assert index.propose(["niacinamide"]).candidates[0].via == "exact_inci"


def test_same_key_for_two_ingredients_is_low(tmp_path) -> None:
    """INCI `Water`는 정제수와 탄산수 둘 다에 있다. 하나를 고를 수 없으면 사람이 본다."""
    build_db(tmp_path / "m.sqlite")
    proposal = MasterIndex(tmp_path / "m.sqlite").propose(["Water"])
    assert (proposal.proposed_id, proposal.confidence) == (None, "low")
    assert {c.ingredient_id for c in proposal.candidates} == {"i1", "i2"}


def test_typo_gets_fuzzy_candidates_but_never_auto_high(tmp_path) -> None:
    build_db(tmp_path / "m.sqlite")
    proposal = MasterIndex(tmp_path / "m.sqlite").propose(["Polyquarternium-22"])
    assert proposal.confidence != "high"
    assert proposal.candidates[0].ingredient_id == "i5"


def test_full_name_is_tried_before_slash_alternatives(tmp_path) -> None:
    """`/` 이름은 전체 이름이 마스터에 있으면 그것이 먼저고, 없을 때만 대안을 본다."""
    build_db(tmp_path / "m.sqlite")
    conn = sqlite3.connect(tmp_path / "m.sqlite")
    conn.execute("insert into ingredients values ('i7','정제수/탄산수','Water/Soda Water')")
    conn.commit()
    conn.close()
    index = MasterIndex(tmp_path / "m.sqlite")
    assert index.propose(["정제수/탄산수", "정제수", "탄산수"]).proposed_id == "i7"
    assert index.propose(["정제수/없는성분", "정제수", "없는성분"]).proposed_id == "i1"


def test_candidate_generator_does_not_import_the_matchers() -> None:
    """후보를 매처로 뽑으면 정답이 매처 쪽으로 쏠린다. 모듈이 매처 패키지를 가져오지 않는다."""
    source = Path(normalize_candidates.__file__).read_text(encoding="utf-8")
    assert "flipfact.normalize" not in source
    assert "rapidfuzz" not in source.replace("rapidfuzz가 아니라", "")
