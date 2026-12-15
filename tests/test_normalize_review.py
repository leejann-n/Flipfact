from datetime import datetime

import pytest

from flipfact.eval.normalize_gold import GoldLabel
from flipfact.eval.normalize_review import (
    apply_answers,
    parse_answer,
    read_answers,
    record_answer,
)


def test_parse_answer_accepts_only_the_two_formats() -> None:
    assert parse_answer(" O ") == "o"
    assert parse_answer("x 정제수") == "x:정제수"
    for bad in ("ㅇㅋ", "x", "x   ", "yes"):
        with pytest.raises(ValueError):
            parse_answer(bad)


def test_record_answer_never_overwrites_and_rejects_unknown_numbers(tmp_path) -> None:
    path = tmp_path / "answers.csv"
    record_answer(path, 1, "o", 5, now=datetime(2026, 12, 15, 12, 0))
    record_answer(path, 2, "x not_in_master", 5)
    assert read_answers(path) == {1: "o", 2: "x:not_in_master"}
    with pytest.raises(ValueError, match="이미"):
        record_answer(path, 1, "o", 5)
    with pytest.raises(ValueError, match="큐에 없는"):
        record_answer(path, 9, "o", 5)


def label(index: int, split: str = "test") -> GoldLabel:
    return GoldLabel(
        split=split,
        product_id="ko-001",
        token_index=index,
        token_sha8="x",
        kind="ingredient",
        ingredient_ids=("ing_a",),
        source="auto_exact",
        tier="A",
        needs_review=False,
    )


QUEUE = [
    {"no": 1, "rows": [["ko-001", 0], ["ko-001", 1]]},
    {"no": 2, "rows": [["ko-001", 2]]},
    {"no": 3, "rows": [["ko-001", 3]]},
]


def test_only_answered_groups_are_marked_and_unanswered_stay_untouched() -> None:
    labels = [label(i) for i in range(5)]
    result = apply_answers(labels, QUEUE, {1: "o"})
    assert [lab.checked for lab in result] == ["human", "human", "", "", ""]


def test_correction_replaces_the_label_with_the_humans_answer() -> None:
    result = apply_answers([label(2)], QUEUE, {2: "x:parse_error"})
    assert (result[0].kind, result[0].ingredient_ids, result[0].source, result[0].checked) == (
        "parse_error",
        (),
        "human",
        "human",
    )


def test_dev_labels_are_never_touched() -> None:
    result = apply_answers([label(0, split="dev")], QUEUE, {1: "o"})
    assert result[0].checked == ""


def test_unknown_correction_is_an_error_not_a_guess(tmp_path) -> None:
    import sqlite3

    db = tmp_path / "m.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("create table ingredients (id text, name_ko text, name_inci text)")
    conn.execute("insert into ingredients values ('ing_z', '정제수', 'Water')")
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="마스터 항목"):
        apply_answers([label(2)], QUEUE, {2: "x:존재하지않는성분"}, db)
    result = apply_answers([label(2)], QUEUE, {2: "x:정제수"}, db)
    assert result[0].ingredient_ids == ("ing_z",)


def test_memo_column_is_actually_written_to_the_file(tmp_path) -> None:
    path = tmp_path / "answers.csv"
    record_answer(path, 1, "x ambiguous", 3, memo="이유")
    assert "이유" in path.read_text(encoding="utf-8")


def _rule_table(tmp_path):
    import sqlite3

    from flipfact.eval.normalize_candidates import MasterIndex
    from flipfact.eval.normalize_rules import NameKeyTable

    db = tmp_path / "m.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("create table ingredients (id text, name_ko text, name_inci text)")
    conn.execute("create table ingredient_aliases (ingredient_id text, alias text)")
    conn.execute("insert into ingredients values ('ing_a', '정제수', 'Water')")
    conn.execute("insert into ingredients values ('ing_g', '글리세린', 'Glycerin')")
    conn.commit()
    conn.close()
    return NameKeyTable(MasterIndex(db))


def _item(no: int, token: str, kind: str, ids: list[str], row: int) -> dict:
    return {"no": no, "token": token, "kind": kind, "label_ids": ids, "rows": [["ko-001", row]]}


def test_rule_checks_mark_rule_and_rule_r4_separately_and_skip_the_rest(tmp_path) -> None:
    from flipfact.eval.normalize_review import apply_rule_checks

    table = _rule_table(tmp_path)
    queue = [
        _item(1, "가짜성분제 2제: 정제수", "parse_error", [], 0),  # R2가 확정, 라벨과 같음 → rule
        _item(2, ": 정제수", "ingredient", ["ing_a"], 1),  # R4만 → rule_r4
        _item(3, "정제수.", "ingredient", ["ing_a"], 2),  # 키가 같음 → rule_r4
        _item(4, "water", "ingredient", ["ing_a"], 3),  # 유일한 영문 INCI와 키가 같음 → rule_r5
        _item(
            5, "가짜성분제 2제: 정제수", "ingredient", ["ing_a"], 4
        ),  # 규칙이 라벨과 다름 → 미확인
        _item(6, "가짜 : 설명", "parse_error", [], 5),  # 사람이 이미 답함 → 건드리지 않음
    ]
    labels = [label(i) for i in range(6)]
    labels = [lab.model_copy(update={"product_id": "ko-001"}) for lab in labels]
    result = apply_rule_checks(labels, queue, {6: "o"}, table)
    assert [lab.checked for lab in result] == ["rule", "rule_r4", "rule_r4", "rule_r5", "", ""]
    assert "R2_set_label" in result[0].note


def test_rule_checks_never_overwrite_a_human_check(tmp_path) -> None:
    from flipfact.eval.normalize_review import apply_rule_checks

    table = _rule_table(tmp_path)
    queue = [_item(1, ": 정제수", "ingredient", ["ing_a"], 0)]
    human = label(0).model_copy(update={"product_id": "ko-001", "checked": "human"})
    assert apply_rule_checks([human], queue, {}, table)[0].checked == "human"


def test_table_shows_token_label_name_and_inci_side_by_side() -> None:
    from flipfact.eval.normalize_review import format_table

    text = format_table(
        [
            {
                "no": 43,
                "token": "Water",
                "kind": "ingredient",
                "label_name": "정제수",
                "label_inci": "Water",
            },
            {"no": 44, "token": "x", "kind": "not_in_master", "label_name": "", "label_inci": ""},
        ]
    )
    assert "| 43 | Water | 정제수 | Water |" in text
    assert "| 44 | x | (not_in_master) |  |" in text
