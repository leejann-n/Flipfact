# ruff: noqa: E501  (한국어 설명 줄 길이)
import pytest

from flipfact.eval.normalize_gold import (
    INGREDIENT,
    NOT_IN_MASTER,
    GoldLabel,
    read_labels,
    token_sha8,
    verify_labels,
    write_labels,
)
from flipfact.normalize.parser import parse_ingredients


def label(**overrides: object) -> GoldLabel:
    base: dict[str, object] = {
        "split": "dev",
        "product_id": "ko-001",
        "token_index": 0,
        "token_sha8": "abcd1234",
        "kind": INGREDIENT,
        "ingredient_ids": ("ing_x",),
        "source": "auto_exact",
        "tier": "A",
        "needs_review": False,
    }
    base.update(overrides)
    return GoldLabel(**base)  # type: ignore[arg-type]


def test_roundtrip_keeps_multiple_accepted_ids(tmp_path) -> None:
    path = tmp_path / "labels.csv"
    labels = [
        label(ingredient_ids=("ing_a", "ing_b")),
        label(kind=NOT_IN_MASTER, ingredient_ids=(), token_index=1),
    ]
    write_labels(path, labels)
    assert read_labels(path) == labels


def test_labels_file_has_no_ingredient_text(tmp_path) -> None:
    path = tmp_path / "labels.csv"
    write_labels(path, [label()])
    assert "정제수" not in path.read_text(encoding="utf-8")


def test_kind_must_match_ids(tmp_path) -> None:
    path = tmp_path / "labels.csv"
    write_labels(path, [label(kind=NOT_IN_MASTER, ingredient_ids=("ing_x",))])
    with pytest.raises(ValueError, match="맞지 않다"):
        read_labels(path)


def test_verify_detects_changed_tokens() -> None:
    tokens = parse_ingredients("정제수, 글리세린")
    good = label(token_index=1, token_sha8=token_sha8(tokens[1]))
    bad = label(token_index=0, token_sha8=token_sha8(tokens[1]))
    gone = label(product_id="ko-999")
    assert verify_labels([good], {"ko-001": tokens}) == []
    assert verify_labels([bad, gone], {"ko-001": tokens}) == [
        "mismatch:ko-001:0",
        "missing_product:ko-999",
    ]


def test_committed_english_labels_still_point_at_the_same_tokens() -> None:
    """커밋된 영문 원문(OBF)과 라벨 파일이 어긋나지 않는다. 브랜드 원문은 로컬 전용이라 있는 것만 본다."""
    from pathlib import Path

    from flipfact.ingest.products import load_available_records

    records = load_available_records(Path("data/raw/products"))
    labels = read_labels(Path("data/eval/normalize_labels.csv"))
    tokens = {r.product_id: parse_ingredients(r.raw_text) for r in records}
    present = [lab for lab in labels if lab.product_id in tokens]
    assert any(lab.product_id.startswith("en-") for lab in present)
    assert verify_labels(present, tokens) == []
