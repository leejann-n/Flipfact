"""계열명 표 로더와 계열 후보 탐색 테스트."""

import csv
from pathlib import Path

import pytest

from flipfact.config import FAMILIES_PATH
from flipfact.regulation.families import (
    FamilyDataError,
    find_series_candidates,
    load_families,
)
from flipfact.regulation.index import RuleRecord


def rule(rid: str, name: str, seq: int) -> RuleRecord:
    return RuleRecord(
        id=rid,
        source_id=f"고시 별표 2 기타 #{seq}",
        law_name="화장품 안전기준 등에 관한 규정",
        notice_no="식품의약품안전처고시 제2026-19호",
        effective_date="2026-03-18",
        annex=2,
        category="기타",
        seq=seq,
        name=name,
    )


RULES = [
    rule("a2-기타-0006", "α-다마스콘(시스-로즈 케톤-1)", 6),
    rule("a2-기타-0011", "로즈 케톤-3", 11),
    rule("a2-기타-0012", "로즈 케톤-4", 12),
    rule("a2-기타-0014", "시스-로즈 케톤-2", 14),
    rule("a2-기타-0023", "머스크케톤", 23),
]
HEADER = ["family_alias", "member_rule_id", "source_id", "note"]


def write_csv(path: Path, rows: list[list[str]], header: list[str] = HEADER) -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    return path


def row(rule_id: str, seq: int, alias: str = "rose ketones") -> list[str]:
    return [alias, rule_id, f"고시 별표 2 기타 #{seq}", "계열명"]


def test_valid_table_connects_alias_to_all_members(tmp_path: Path) -> None:
    path = write_csv(
        tmp_path / "f.csv",
        [row("a2-기타-0011", 11), row("a2-기타-0012", 12), row("a2-기타-0006", 6)],
    )

    family = load_families(path, rules=RULES).lookup("Rose Ketones")

    assert family is not None
    assert family.rule_ids == ("a2-기타-0011", "a2-기타-0012", "a2-기타-0006")


def test_unknown_alias_has_no_family(tmp_path: Path) -> None:
    table = load_families(write_csv(tmp_path / "f.csv", [row("a2-기타-0011", 11)]), rules=RULES)

    assert table.lookup("로즈케톤-3") is None  # 개별 성분 이름은 계열이 아니다
    assert table.lookup("musk ketone") is None


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ([row("a2-기타-9999", 99)], "별표에 없는 규칙 id"),
        (
            [["rose ketones", "a2-기타-0011", "고시 별표 2 기타 #99", "x"]],
            "source_id가 별표와 다르다",
        ),
        ([row("a2-기타-0011", 11), row("a2-기타-0011", 11)], "중복"),
        ([["", "a2-기타-0011", "고시 별표 2 기타 #11", "x"]], "필요하다"),
    ],
)
def test_invalid_rows_are_rejected_with_file_and_row(
    tmp_path: Path, rows: list[list[str]], message: str
) -> None:
    path = write_csv(tmp_path / "f.csv", rows)

    with pytest.raises(FamilyDataError, match=message) as error:
        load_families(path, rules=RULES)

    assert "f.csv:" in str(error.value)


def test_one_bad_row_rejects_the_whole_table(tmp_path: Path) -> None:
    path = write_csv(tmp_path / "f.csv", [row("a2-기타-0011", 11), row("a2-기타-9999", 99)])

    with pytest.raises(FamilyDataError):
        load_families(path, rules=RULES)


def test_missing_column_is_rejected(tmp_path: Path) -> None:
    path = write_csv(tmp_path / "f.csv", [["rose ketones", "a2-기타-0011"]], header=HEADER[:2])

    with pytest.raises(FamilyDataError, match="필수 열"):
        load_families(path, rules=RULES)


def test_series_candidates_group_numbered_names_including_parenthesis() -> None:
    (candidate,) = find_series_candidates(RULES)

    assert candidate.stem == "로즈케톤"
    assert candidate.rule_ids == ["a2-기타-0006", "a2-기타-0011", "a2-기타-0012", "a2-기타-0014"]


def test_series_candidates_need_enough_members() -> None:
    assert find_series_candidates(RULES, min_size=5) == []


def test_committed_family_table_is_well_formed() -> None:
    with FAMILIES_PATH.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert rows, "계열 표가 비어 있다"
    assert all(r["source_id"].strip() and r["member_rule_id"].strip() for r in rows)
    rose = [r["member_rule_id"] for r in rows if r["family_alias"] == "rose ketones"]
    assert len(rose) == len(set(rose)) == 9  # 사용자가 확인한 로즈 케톤 계열 9개
