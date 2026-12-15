"""규정 항목 <-> 마스터 연결 테스트 (작은 합성 입력)."""

import sqlite3
from pathlib import Path

from flipfact.eval.regulation_link import (
    CAS_METHOD,
    UNLINKED,
    MasterRecord,
    RuleRecord,
    link_rules,
    load_link_inputs,
    summarize_links,
)


def master(mid: str, name: str, *, cas=(), aliases=(), inci=None) -> MasterRecord:  # type: ignore[no-untyped-def]
    return MasterRecord(id=mid, name_ko=name, cas=list(cas), aliases=list(aliases), name_inci=inci)


def rule(rid: str, annex: int, name: str, *, cas=(), category="") -> RuleRecord:  # type: ignore[no-untyped-def]
    return RuleRecord(id=rid, annex=annex, category=category, names=[name], cas=list(cas))


MASTERS = [
    master("m1", "클로로자이레놀", cas=["88-04-0"], inci="Chloroxylenol"),
    master("m2", "메틸렌글라이콜"),
    master("m3", "스파르테인", aliases=["스파르테인설페이트"]),
    master("m4", "다른성분", cas=["88-04-0"]),  # 같은 CAS를 가진 다른 성분
]
RULES = [
    rule("r1", 2, "클로로자이레놀", cas=["88-04-0"], category="보존제"),
    rule("r2", 1, "메칠렌글라이콜"),
    rule("r3", 1, "스파르테인 및 그 염류"),
    rule("r4", 1, "마스터에없는금지성분", cas=["1-1-1"]),
]


def test_cas_link_takes_precedence_and_name_link_is_kept_for_reference() -> None:
    links = {link.rule_id: link for link in link_rules(RULES, MASTERS)}

    assert links["r1"].method == CAS_METHOD
    assert links["r1"].master_ids == ["m1", "m4"]  # 같은 CAS를 가진 성분이 둘이면 둘 다
    assert links["r1"].name_master_ids == ["m1"]


def test_name_levels_link_rules_without_cas() -> None:
    links = {link.rule_id: link for link in link_rules(RULES, MASTERS)}

    assert (links["r2"].method, links["r2"].master_ids) == ("VARIANT", ["m2"])
    assert (links["r3"].method, links["r3"].master_ids) == ("GROUP", ["m3"])


def test_unlinked_rules_are_reported() -> None:
    links = {link.rule_id: link for link in link_rules(RULES, MASTERS)}

    assert links["r4"].method == UNLINKED and links["r4"].master_ids == []


def test_summary_counts_methods_groups_and_consistency() -> None:
    links = link_rules(RULES, MASTERS)

    summary = summarize_links(RULES, links, MASTERS)

    assert summary["전체"] == 4 and summary["연결"] == 3
    assert summary["연결률"] == 0.75
    assert summary["방법별"] == {
        "CAS": 1,
        "EXACT": 0,
        "VARIANT": 1,
        "GROUP": 1,
        "ENGLISH": 0,
        "UNLINKED": 1,
    }
    assert summary["성분 2개 이상에 연결"] == 1
    assert summary["CAS와 이름이 모두 연결"] == 1
    assert summary["그중 같은 성분을 가리킴"] == 1
    assert summary["구분별 연결률"]["별표 1"] == {"전체": 3, "연결": 2}  # type: ignore[index]
    assert summary["마스터 중 CAS가 있는 성분 수"] == 2


def test_load_link_inputs_reads_the_build_db_schema(tmp_path: Path) -> None:
    db = tmp_path / "t.sqlite"
    with sqlite3.connect(db) as conn:
        conn.executescript(
            """
            CREATE TABLE regulation_rules (id TEXT, annex INTEGER, category TEXT, name TEXT);
            CREATE TABLE regulation_rule_names (rule_id TEXT, kind TEXT, name TEXT);
            CREATE TABLE regulation_rule_cas (rule_id TEXT, cas_no TEXT);
            CREATE TABLE ingredients (id TEXT, name_ko TEXT, name_inci TEXT);
            CREATE TABLE ingredient_cas (ingredient_id TEXT, cas_no TEXT);
            CREATE TABLE ingredient_aliases (ingredient_id TEXT, alias TEXT);
            INSERT INTO regulation_rules VALUES ('r1', 2, '보존제', '가나다');
            INSERT INTO regulation_rule_cas VALUES ('r1', '1-1-1');
            INSERT INTO ingredients VALUES ('m1', '가나다', 'Ganada');
            INSERT INTO ingredient_cas VALUES ('m1', '1-1-1');
            INSERT INTO ingredient_aliases VALUES ('m1', '가나다류');
            """
        )

    rules, masters = load_link_inputs(db)

    assert rules[0].cas == ["1-1-1"] and rules[0].category == "보존제"
    assert masters[0].aliases == ["가나다류"] and masters[0].cas == ["1-1-1"]
