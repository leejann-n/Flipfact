"""지식 문서 대상 성분 선정(K2) 테스트."""

from pathlib import Path

from flipfact.rag.select_ingredients import (
    count_dev_products,
    has_specific_definition,
    select_ingredients,
    write_selection,
)

NAMES = {f"i{n}": f"성분{n}" for n in range(1, 8)}
GENERIC = "이 원료는 다음의 구조를 갖는 유기화합물이다."
SPECIFIC = "이 원료는 가지 Solanum melongena의 열매에서 추출한 것이다."


def test_counts_products_not_occurrences() -> None:
    counts = count_dev_products({"p1": ["i1", "i1", "i2"], "p2": ["i1"]})

    assert counts == {"i1": 2, "i2": 1}


def test_generic_definition_is_not_specific() -> None:
    assert has_specific_definition(SPECIFIC)
    assert not has_specific_definition(GENERIC)
    assert not has_specific_definition(None)
    assert not has_specific_definition("  ")


def test_frequent_requires_min_products_and_a_source_basis() -> None:
    counts = {"i1": 5, "i2": 4, "i3": 3, "i4": 1}
    definitions = {"i1": SPECIFIC, "i2": GENERIC, "i3": GENERIC, "i4": SPECIFIC}
    annex = {"i3": ["a2-1"]}

    chosen = select_ingredients(counts, NAMES, definitions, annex, set(), min_products=2)

    # i2는 근거가 일반 문구뿐이라 빠지고, i4는 제품 수가 모자라 빠진다.
    assert [(c.ingredient_id, c.selection) for c in chosen] == [
        ("i1", "frequent"),
        ("i3", "frequent"),
    ]


def test_annex2_fills_after_frequent_without_duplicates_and_respects_max() -> None:
    counts = {"i1": 5, "i5": 2, "i6": 2, "i7": 0}
    definitions = {"i1": SPECIFIC}
    annex = {"i1": ["a2-1"], "i5": ["a2-5"], "i6": ["a2-6"], "i7": ["a2-7"]}

    chosen = select_ingredients(
        counts, NAMES, definitions, annex, {"i1", "i5", "i6", "i7"}, frequent_count=1, max_total=3
    )

    assert [(c.ingredient_id, c.selection) for c in chosen] == [
        ("i1", "frequent"),
        ("i5", "annex2"),  # 빈도가 같으면 id 순
        ("i6", "annex2"),
    ]


def test_selection_is_deterministic_and_written_without_raw_text(tmp_path: Path) -> None:
    counts = {"i1": 2, "i2": 2}
    definitions = {"i1": SPECIFIC, "i2": SPECIFIC}
    first = select_ingredients(counts, NAMES, definitions, {}, set())
    second = select_ingredients(dict(reversed(list(counts.items()))), NAMES, definitions, {}, set())
    assert first == second

    path = tmp_path / "sel.csv"
    write_selection(path, first)
    text = path.read_text(encoding="utf-8")
    assert text.splitlines()[0].startswith("ingredient_id,name_ko,selection")
    assert "Solanum" not in text
