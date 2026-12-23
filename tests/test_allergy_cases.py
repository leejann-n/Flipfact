"""알레르기 평가 사례 생성기 테스트 (ADR-044). 정규화 모듈과 코드를 공유하지 않는다."""

import random
import sqlite3
from pathlib import Path

import pytest

from flipfact.eval.allergy_cases import (
    HandwrittenVariant,
    Quota,
    _NeighborIndex,
    build_split_cases,
    check_quotas,
    dice,
    make_spacing_variant,
    make_typo,
)
from flipfact.eval.allergy_master import AllergyMaster, allergy_key
from flipfact.eval.allergy_split import AllergySplit


def levenshtein(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


KO = ["페녹시에탄올", "하이알루로닉애씨드", "나이아신아마이드", "소듐라우릴설페이트"]
EN = ["Phenoxyethanol", "Hyaluronic Acid", "Sodium Lauryl Sulfate"]


@pytest.fixture
def master(tmp_path: Path) -> AllergyMaster:
    """가짜 성분 60개. 이름은 서로 달라서 모호하지 않고, 몇 개는 이웃(비슷한 이름)이다."""
    path = tmp_path / "m.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        create table ingredients (id text, name_ko text, name_inci text, cas_raw text);
        create table ingredient_aliases (ingredient_id text, alias text);
        create table ingredient_cas (ingredient_id text, cas_no text);
        """
    )
    stems = ["알파", "베타", "감마", "델타", "엡실", "제타"]
    bodies = [
        "라우릴설페이트",
        "스테아릴알코올",
        "카프릴릭에스터",
        "미리스틱글루타메이트",
        "하이드록시프로필",
    ]
    rows = []
    n = 0
    for s in stems:
        for b in bodies:
            n += 1
            inci = f"{chr(97 + n // 6)}{chr(104 + n % 6)}xyl{n}"  # 앞 4글자가 서로 다른 이름
            rows.append((f"i{n:02d}", f"{s}{b}", inci, None))
    # 이웃: i01(알파라우릴설페이트)과 이름이 거의 같은 다른 성분
    rows.append(("n01", "알파라우레스설페이트", "Alphalaureth Sulfate", None))
    rows.append(("n02", "알파라우릴설페이트나트륨", "Sodium Alphalauryl Sulfate", None))
    rows += [
        ("p01", "스위트아몬드오일", "Prunus Amygdalus Dulcis Oil", None),
        ("p02", "스위트아몬드씨", "Prunus Amygdalus Dulcis Seed", None),
        ("p03", "스위트아몬드아미노산", "Sweet Almond Amino Acids", None),
        ("q01", "하이알루로닉애씨드", "Hyaluronic Acid", None),
        ("q02", "소듐하이알루로네이트", "Sodium Hyaluronate", None),
        ("r01", "부틸렌글라이콜", "Butylene Glycol", None),
        ("r02", "펜틸렌글라이콜", "Pentylene Glycol", None),
    ]
    conn.executemany("insert into ingredients values (?,?,?,?)", rows)
    conn.execute("insert into ingredient_aliases values ('i01', '구알파라우릴')")
    conn.commit()
    conn.close()
    return AllergyMaster(path)


def test_typo_is_one_edit_away_never_a_master_string_and_deterministic() -> None:
    known: set[str] = set()
    for source in KO + EN:
        typo = make_typo(source, random.Random(3), known_keys=known)
        assert typo is not None and typo != source
        assert levenshtein(source, typo) <= 2
        assert allergy_key(typo) != allergy_key(source)
        assert typo == make_typo(source, random.Random(3), known_keys=known)


def test_typo_that_collides_with_another_master_name_is_rejected() -> None:
    source = "페녹시에탄올"
    # 가능한 모든 한 글자 오타를 알려진 이름으로 막으면 None을 돌려준다
    rng = random.Random(1)
    blocked: set[str] = set()
    for _ in range(300):
        t = make_typo(source, rng, known_keys=blocked)
        if t is None:
            break
        blocked.add(allergy_key(t))
    assert make_typo(source, random.Random(9), known_keys=blocked) is None


def test_spacing_variant_keeps_the_key_but_changes_the_letters() -> None:
    for source in KO + EN:
        variant = make_spacing_variant(source, random.Random(5), is_master_string=lambda _: False)
        assert variant is not None and variant != source
        assert allergy_key(variant) == allergy_key(source)


def test_spacing_variant_is_not_a_literal_master_string() -> None:
    master_literals = {"phenoxyethanol", "PHENOXYETHANOL", "Phenoxy Ethanol"}
    for seed in range(20):
        v = make_spacing_variant(
            "Phenoxyethanol", random.Random(seed), is_master_string=lambda t: t in master_literals
        )
        assert v is None or v not in master_literals


def test_dice_is_one_for_equal_strings_and_lower_for_different_ones() -> None:
    assert dice("알파라우릴설페이트", "알파라우릴설페이트") == 1.0
    assert dice("알파라우릴설페이트", "알파라우레스설페이트") > dice(
        "알파라우릴설페이트", "감마하이드록시프로필"
    )


def quotas() -> Quota:
    return Quota(
        positives=12, negatives=12, typo=3, spacing=3, old_name=1, english_alias=1, master_max=4
    )


def build(master: AllergyMaster, split: str = "test"):
    ids = [f"i{n:02d}" for n in range(1, 31)]
    spl = AllergySplit(
        seed=1,
        test_fraction=0.5,
        dev=ids[:15] if split == "dev" else [],
        test=ids if split == "test" else [],
        excluded={},
    )
    hand = [
        HandwrittenVariant("i01", "구알파라우릴", "old_name", "high"),
        HandwrittenVariant("i02", "Betastearyl-alcohol X", "english_alias", "high"),
        HandwrittenVariant("i03", "의심스러운이름", "english_alias", "low"),
    ]
    return build_split_cases(
        split, spl, master, hand, quota=quotas(), seed=11, banned_ids={"i30"}, max_input_chars=40
    )


def test_positive_cases_contain_the_same_ingredient_and_negatives_do_not(
    master: AllergyMaster,
) -> None:
    result = build(master)
    assert result.cases
    for case in result.cases:
        present = any(master.same_ingredient(case.input_id, t.ingredient_id) for t in case.tokens)
        assert present == case.expected_present
        assert case.variant_source in {"script", "handwritten"}
    assert any(c.expected_present for c in result.cases)
    assert any(not c.expected_present for c in result.cases)


def test_banned_and_low_confidence_never_become_cases(master: AllergyMaster) -> None:
    result = build(master)
    for case in result.cases:
        assert case.input_id != "i30"
        assert all(t.ingredient_id != "i30" for t in case.tokens)
        assert case.input != "의심스러운이름"
    # 확신이 낮은 직접 작성 변형은 needs_human으로 간다
    assert any(n.kind == "handwritten_low_confidence" for n in result.needs_human)


def test_negative_with_neighbor_includes_a_similar_but_different_ingredient(
    master: AllergyMaster,
) -> None:
    result = build(master)
    with_neighbor = [c for c in result.cases if not c.expected_present and c.neighbor_id]
    assert with_neighbor
    for case in with_neighbor:
        assert any(t.ingredient_id == case.neighbor_id for t in case.tokens)
        assert not master.same_ingredient(case.input_id, case.neighbor_id)


def test_cases_are_deterministic_for_the_same_seed(master: AllergyMaster) -> None:
    assert build(master).cases == build(master).cases


def test_input_longer_than_service_limit_is_not_used(master: AllergyMaster) -> None:
    result = build(master)
    assert all(len(c.input) <= 40 for c in result.cases)


def test_quota_check_reports_shortfalls_and_the_two_thirds_rule(master: AllergyMaster) -> None:
    result = build(master)
    report = check_quotas(result.cases, quotas())
    assert set(report.counts) >= {"positives", "negatives", "typo", "spacing"}
    short = check_quotas(result.cases, Quota(500, 500, 100, 100, 100, 100, 1))
    assert short.shortfalls  # 못 채운 항목이 이름과 함께 나온다


def test_salt_or_processing_variants_are_not_used_as_neighbors(master: AllergyMaster) -> None:
    index = _NeighborIndex(master, master.all_ids())
    # 한쪽 이름이 다른 쪽을 품는 쌍(염 형태 차이 가능)은 의심 쌍이다
    assert index.variant_suspect("i01", "n02")
    # 이름이 비슷하지만 서로 다른 물질로 보이는 쌍은 의심 쌍이 아니다
    assert not index.variant_suspect("i01", "n01")


def test_suspect_neighbors_are_audited_not_sent_to_needs_human(master: AllergyMaster) -> None:
    result = build(master)
    assert all(n.kind != "neighbor_variant_suspect" for n in result.needs_human)
    for case in result.cases:
        if case.neighbor_id:
            assert not _NeighborIndex(master, master.all_ids()).variant_suspect(
                case.input_id, case.neighbor_id
            )


def test_part_and_salt_differences_are_suspect_but_different_substances_are_not(
    master: AllergyMaster,
) -> None:
    index = _NeighborIndex(master, master.all_ids())
    assert index.variant_suspect("p01", "p02")  # 오일 ↔ 씨: 부위·가공 차이
    assert index.variant_suspect("q01", "q02")  # 산 ↔ 소듐염: 염 형태 차이
    assert not index.variant_suspect("r01", "r02")  # 부틸렌 ↔ 펜틸렌: 다른 물질


def test_no_list_token_is_a_salt_or_part_variant_of_the_input(master: AllergyMaster) -> None:
    index = _NeighborIndex(master, master.all_ids())
    for case in build(master).cases:
        if case.expected_present:
            continue
        for token in case.tokens:
            assert not index.variant_suspect(case.input_id, token.ingredient_id, prefix=4)


def test_names_sharing_a_long_prefix_are_suspect(master: AllergyMaster) -> None:
    index = _NeighborIndex(master, master.all_ids())
    assert index.variant_suspect("p01", "p03")  # 같은 식물 이름으로 시작하고 뒤만 다르다
    assert not index.variant_suspect("r01", "q02")


def hand_build(master: AllergyMaster, items: list[HandwrittenVariant]):
    ids = [f"i{n:02d}" for n in range(1, 31)]
    spl = AllergySplit(seed=1, test_fraction=0.5, dev=[], test=ids, excluded={})
    return build_split_cases(
        "test", spl, master, items, quota=quotas(), seed=11, banned_ids=set(), max_input_chars=40
    )


def test_human_confirmed_variant_is_used_and_human_excluded_is_not(master: AllergyMaster) -> None:
    items = [
        HandwrittenVariant("i04", "확인된별칭", "old_name", "human_confirmed"),
        HandwrittenVariant("i05", "제외된별칭", "english_alias", "human_excluded"),
    ]
    result = hand_build(master, items)
    inputs = {c.input for c in result.cases}
    assert "확인된별칭" in inputs
    assert "제외된별칭" not in inputs
    # 사람이 이미 판단한 항목은 다시 needs_human으로 가지 않는다
    assert result.needs_human == []
    assert result.dropped["human_excluded"] == 1


def test_loader_accepts_human_decisions_and_rejects_unknown_confidence(tmp_path: Path) -> None:
    from flipfact.eval.allergy_cases import load_handwritten

    path = tmp_path / "h.csv"
    header = "ingredient_id,input,variant_type,confidence,note\n"
    path.write_text(
        header + "a,x,old_name,human_confirmed,\nb,y,english_alias,human_excluded,\n",
        encoding="utf-8",
    )
    assert [i.confidence for i in load_handwritten(path)] == ["human_confirmed", "human_excluded"]
    path.write_text(header + "a,x,old_name,maybe,\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_handwritten(path)
