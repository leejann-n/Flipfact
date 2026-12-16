"""별표 이름·CAS 색인 테스트. 이름은 실제 별표 항목의 표기를 그대로 옮긴 작은 입력이다."""

import json
import sqlite3
from pathlib import Path

from flipfact.ingest.db import SCHEMA
from flipfact.regulation.index import NameHit, RuleIndex, RuleRecord, load_rules


def rule(rid: str, name: str, *, lines=None, chem=(), cas=(), annex=2) -> RuleRecord:  # type: ignore[no-untyped-def]
    return RuleRecord(
        id=rid,
        source_id=f"고시 {rid}",
        law_name="화장품 안전기준 등에 관한 규정",
        notice_no="식품의약품안전처고시 제2026-19호",
        effective_date="2026-03-18",
        annex=annex,
        category="기타" if annex == 2 else "",
        seq=1,
        name=name,
        name_lines=lines or [name],
        chemical_names=list(chem),
        cas=list(cas),
    )


ROSE_KETONES = [
    rule("a2-기타-0006", "α-다마스콘(시스-로즈 케톤-1)"),
    rule("a2-기타-0011", "로즈 케톤-3"),
    rule("a2-기타-0012", "로즈 케톤-4"),
    rule("a2-기타-0014", "시스-로즈 케톤-2"),
]
INDEX = RuleIndex(
    [
        *ROSE_KETONES,
        rule(
            "a1-all-0004",
            "구아네티딘 및 그 염류",
            chem=["구아네티딘", "구아네티딘 하이드로클로라이드"],
            cas=["55-65-2"],
            annex=1,
        ),
        rule("a1-all-0900", "트리클로로에틸렌 (예 : 트라이클로로에틸렌)", annex=1),
        rule("a2-보존제-0100", "메칠파라벤", cas=["99-76-3"]),
        rule("a1-all-0555", "납", annex=1),
        rule("a1-all-0556", "무엇인가 (1)", annex=1),
    ]
)


def hits(text: str) -> list[tuple[str, str, str]]:
    return [(h.rule_id, h.via, h.level) for h in INDEX.lookup_name(text)]


def test_annex_name_with_space_matches_label_without_space() -> None:
    assert hits("로즈케톤-3") == [("a2-기타-0011", "name", "exact")]
    assert hits("ROSE KETONE-3") == []  # 영문 별칭은 이 색인에 없다(계열 표·마스터 CAS가 맡는다)


def test_similar_numbered_names_do_not_cross_match() -> None:
    assert [h.rule_id for h in INDEX.lookup_name("로즈케톤-4")] == ["a2-기타-0012"]
    assert INDEX.lookup_name("로즈케톤-5") == []  # 이 작은 색인에는 -5가 없다


def test_name_before_and_inside_trailing_parenthesis() -> None:
    assert hits("α-다마스콘") == [("a2-기타-0006", "name_base", "exact")]
    assert hits("시스-로즈케톤-1") == [("a2-기타-0006", "name_paren", "exact")]


def test_group_stem_and_chemical_names() -> None:
    by_via = {via for _, via, _ in hits("구아네티딘")}
    assert by_via == {"chemical_name", "group_stem"}
    assert hits("구아네티딘 하이드로클로라이드") == [("a1-all-0004", "chemical_name", "exact")]
    assert hits("구아네티딘 및 그 염류") == [("a1-all-0004", "name", "exact")]


def test_example_names_are_indexed() -> None:
    assert ("a1-all-0900", "example", "exact") in hits("트라이클로로에틸렌")


def test_legacy_spelling_matches_at_variant_level() -> None:
    assert hits("메틸파라벤") == [("a2-보존제-0100", "name", "variant")]
    assert hits("메칠파라벤") == [("a2-보존제-0100", "name", "exact")]


def test_single_character_full_name_is_indexed_but_short_aliases_are_not() -> None:
    assert hits("납") == [("a1-all-0555", "name", "exact")]
    assert hits("1") == []  # "(1)"은 별칭 키로 쓰지 않는다(짧은 키는 우연히 겹친다)


def test_cas_lookup() -> None:
    assert INDEX.lookup_cas("99-76-3") == ["a2-보존제-0100"]
    assert INDEX.lookup_cas("1-1-1") == []


def test_unknown_name_has_no_hit() -> None:
    assert INDEX.lookup_name("정제수") == []


def test_lookup_is_deterministic() -> None:
    assert INDEX.lookup_name("구아네티딘") == sorted(
        INDEX.lookup_name("구아네티딘"), key=lambda h: (h.rule_id, h.via, h.level)
    )
    assert all(isinstance(h, NameHit) for h in INDEX.lookup_name("구아네티딘"))


def test_load_rules_reads_names_and_cas(tmp_path: Path) -> None:
    db = tmp_path / "t.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    conn.execute(
        "insert into regulation_rules values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "a1-all-0004",
            "고시 별표 1 #4",
            "화장품 안전기준 등에 관한 규정",
            "식품의약품안전처고시 제2026-19호",
            "2026-03-18",
            1,
            "",
            4,
            "구아네티딘 및 그 염류",
            "구아네티딘 및 그 염류",
            json.dumps(["구아네티딘 및 그 염류"], ensure_ascii=False),
            json.dumps(["1"]),
            0,
            None,
            None,
            None,
            "[]",
        ),
    )
    conn.execute(
        "insert into regulation_rule_names values (?,?,?)",
        ("a1-all-0004", "chemical_name", "구아네티딘"),
    )
    conn.execute("insert into regulation_rule_cas values (?,?)", ("a1-all-0004", "55-65-2"))
    conn.commit()
    conn.close()

    (loaded,) = load_rules(db)

    assert loaded.chemical_names == ["구아네티딘"]
    assert loaded.cas == ["55-65-2"]
    assert loaded.footnote_marks == ["1"]
    assert RuleIndex([loaded]).lookup_cas("55-65-2") == ["a1-all-0004"]
