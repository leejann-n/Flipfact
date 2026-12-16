"""rules 평가셋 (b) 제품 선택과 API 후보 생성 테스트."""

from pathlib import Path

import pytest

from flipfact.eval.regulation_xcheck import ApiRecord
from flipfact.eval.rules_products import (
    CandidateFinder,
    read_product_list,
    select_products,
    write_product_list,
)
from flipfact.normalize.parser import parse_ingredients

SPLITS = {
    "dev": [f"ko-{n:03d}" for n in range(1, 21)] + ["en-001", "en-002", "en-003", "en-004"],
    "test": [f"ko-{n:03d}" for n in range(21, 35)] + ["en-005", "en-006", "en-007"],
}
LANGUAGE = {pid: pid[:2] for ids in SPLITS.values() for pid in ids}
QUOTA = {"dev": {"ko": 15, "en": 3}, "test": {"ko": 10, "en": 2}}


def test_selection_follows_quota_per_split_and_language() -> None:
    chosen = select_products(SPLITS, LANGUAGE, seed=1, quota=QUOTA)

    assert [len(chosen["dev"]), len(chosen["test"])] == [18, 12]
    assert sum(p.startswith("en-") for p in chosen["dev"]) == 3
    assert sum(p.startswith("en-") for p in chosen["test"]) == 2
    assert set(chosen["dev"]) <= set(SPLITS["dev"]) and set(chosen["test"]) <= set(SPLITS["test"])


def test_selection_is_reproducible_and_never_crosses_splits() -> None:
    first = select_products(SPLITS, LANGUAGE, seed=1, quota=QUOTA)

    assert first == select_products(SPLITS, LANGUAGE, seed=1, quota=QUOTA)
    assert first != select_products(SPLITS, LANGUAGE, seed=2, quota=QUOTA)
    assert set(first["dev"]).isdisjoint(first["test"])


def test_selection_rejects_insufficient_pool() -> None:
    with pytest.raises(ValueError, match="적다"):
        select_products(SPLITS, LANGUAGE, seed=1, quota={"dev": {"en": 9}})


def test_product_list_round_trip(tmp_path: Path) -> None:
    chosen = select_products(SPLITS, LANGUAGE, seed=1, quota=QUOTA)
    for split in chosen:
        (tmp_path / split).mkdir()
    write_product_list(tmp_path, chosen)

    assert read_product_list(tmp_path, "dev") == chosen["dev"]


APIS = [
    ApiRecord(id="api1", name_ko="메칠파라벤", names_en=["Methylparaben"], korea_limited=True),
    ApiRecord(id="api2", name_ko="벤조페논-3", names_en=["Benzophenone-3"], korea_limited=True),
    ApiRecord(
        id="api3", name_ko="정제수", names_en=["Water"], korea_limited=False
    ),  # 한국 규제 아님
    ApiRecord(id="api4", name_ko="스파르테인 및 그 염류", korea_prohibited=True),
]


def test_candidates_come_from_korean_restricted_api_entries_only() -> None:
    tokens = parse_ingredients("정제수, 메틸파라벤, Benzophenone-3, 글리세린")

    found = CandidateFinder(APIS).find("p1", tokens)

    assert [(c.token_text, c.api_ids, c.korea_limited) for c in found] == [
        ("메틸파라벤", ["api1"], True),
        ("Benzophenone-3", ["api2"], True),
    ]
    assert all(c.token_sha8 and c.product_id == "p1" for c in found)


def test_candidates_carry_token_index_and_prohibited_flag() -> None:
    tokens = parse_ingredients("정제수, 스파르테인")

    (candidate,) = CandidateFinder(APIS).find("p1", tokens)

    assert (candidate.token_index, candidate.korea_prohibited) == (1, True)


def test_review_sheet_has_blank_answers_and_no_checker_output(tmp_path: Path) -> None:
    from flipfact.eval.rules_products import SHEET_COLUMNS, write_sheet

    tokens = parse_ingredients("정제수, 메틸파라벤")
    candidates = CandidateFinder(APIS).find("p1", tokens)
    path = tmp_path / "sheet.csv"

    write_sheet(path, "dev", candidates)

    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0].split(",") == SHEET_COLUMNS
    assert "메틸파라벤" in lines[1] and "제한" in lines[1]
    assert lines[1].split(",")[SHEET_COLUMNS.index("answer")] == ""
    assert not any(word in lines[0] for word in ("rule", "violation", "confirmed"))
