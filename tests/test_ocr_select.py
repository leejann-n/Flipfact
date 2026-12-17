"""OCR 실제 사진 선정 규칙 (ADR-028과 2026-12-17 변경)."""

from pathlib import Path

from flipfact.ingest.ocr_select import (
    PoolItem,
    Screening,
    image_url,
    korean_pool,
    latin_pool,
    read_screening,
    seeded_order,
    walk,
    write_screening,
)

FIVE = "Aqua, Glycerin, Niacinamide, Panthenol, Phenoxyethanol"


def _image(w: int = 1200, h: int = 800, rev: str = "7") -> dict:
    return {"rev": rev, "imgid": "1", "sizes": {"full": {"w": w, "h": h}}}


def _record(code: str, images: dict, lang: str = "en", **texts: str) -> dict:
    return {
        "code": code,
        "lang": lang,
        "brands_tags": ["xx:b"],
        "images": {"selected": {"ingredients": images}},
        **{f"ingredients_text_{k}": v for k, v in texts.items()},
    }


def _item(code: str, brand: str = "", stratum: str = "ko") -> PoolItem:
    return PoolItem(
        code=code,
        stratum=stratum,
        lang="ko",
        image_key="ingredients_ko",
        rev="1",
        width=1000,
        height=800,
        brand=brand,
    )


def _screen(code: str, decision: str = "include", stratum: str = "ko") -> Screening:
    return Screening(code=code, stratum=stratum, decision=decision)


def test_korean_pool_takes_ko_tag_or_880_barcode_without_needing_text() -> None:
    records = [
        _record("3000000000001", {"ko": _image()}),
        _record("8800000000002", {"en": _image()}),
        _record("3000000000003", {"en": _image()}, en=FIVE),
        _record("8800000000004", {"en": _image(w=100, h=100)}),
    ]

    pool = korean_pool(records)

    assert [(i.code, i.lang, i.stratum) for i in pool] == [
        ("3000000000001", "ko", "ko"),
        ("8800000000002", "en", "ko"),
    ]


def test_korean_pool_prefers_the_korean_image() -> None:
    pool = korean_pool([_record("8800000000002", {"en": _image(), "ko": _image(rev="9")})])

    assert (pool[0].image_key, pool[0].rev) == ("ingredients_ko", "9")


def test_latin_pool_needs_latin_reference_text() -> None:
    records = [
        _record("3000000000001", {"en": _image()}, en=FIVE),
        _record("3000000000002", {"ru": _image()}, lang="ru", ru="Вода, а, б, в, г"),
        _record("3000000000003", {"en": _image()}),
    ]

    assert [i.code for i in latin_pool(records)] == ["3000000000001"]


def test_seeded_order_is_reproducible_and_ignores_input_order() -> None:
    items = [_item(str(n)) for n in range(20)]

    first = [i.code for i in seeded_order(items, 1)]

    assert first == [i.code for i in seeded_order(list(reversed(items)), 1)]
    assert first != [i.code for i in seeded_order(items, 2)]
    assert sorted(first) == sorted(i.code for i in items)


def test_walk_queues_unscreened_items_and_is_not_complete() -> None:
    order = [_item(c) for c in "abcd"]

    result = walk(order, {}, quota=2, brand_counts={}, batch=3)

    assert [i.code for i in result.queue] == ["a", "b", "c"]
    assert result.selected == [] and not result.complete


def test_walk_skips_excluded_and_fills_from_the_next_in_order() -> None:
    order = [_item(c) for c in "abcd"]
    screening = {
        ("a", "ko"): _screen("a", "exclude"),
        ("b", "ko"): _screen("b"),
        ("c", "ko"): _screen("c"),
    }

    result = walk(order, screening, quota=2, brand_counts={})

    assert [i.code for i in result.selected] == ["b", "c"]
    assert result.complete and result.queue == []


def test_walk_is_not_complete_while_an_earlier_item_is_unscreened() -> None:
    order = [_item(c) for c in "abc"]
    screening = {("b", "ko"): _screen("b"), ("c", "ko"): _screen("c")}

    result = walk(order, screening, quota=2, brand_counts={})

    assert not result.complete
    assert [i.code for i in result.queue] == ["a"]


def test_walk_applies_the_brand_cap_across_calls_and_ignores_empty_brands() -> None:
    order = [_item("a", "x"), _item("b", "x"), _item("c", ""), _item("d", "")]
    screening = {(c, "ko"): _screen(c) for c in "abcd"}
    counts = {"x": 1}

    result = walk(order, screening, quota=4, brand_counts=counts)

    assert [i.code for i in result.selected] == ["a", "c", "d"]
    assert counts == {"x": 2}


def test_walk_does_not_queue_items_of_a_full_brand() -> None:
    result = walk([_item("a", "x")], {}, quota=1, brand_counts={"x": 2})

    assert result.queue == []


def test_screening_round_trip_keeps_reason_and_tags(tmp_path: Path) -> None:
    rows = [
        Screening(code="1", stratum="ko", decision="include", tags=("curved", "glare")),
        Screening(code="1", stratum="latin", decision="exclude", reason="has_korean"),
    ]
    path = tmp_path / "s.csv"

    write_screening(rows, path)

    assert read_screening(path) == {("1", "ko"): rows[0], ("1", "latin"): rows[1]}
    assert read_screening(tmp_path / "none.csv") == {}


def test_image_url_splits_long_barcodes_and_pads_to_13_digits() -> None:
    base = "https://images.openbeautyfacts.org/images/products"

    assert image_url("8806364069187", "ingredients_ko", "4") == (
        f"{base}/880/636/406/9187/ingredients_ko.4.full.jpg"
    )
    assert image_url("381370000000", "ingredients_en", "1") == (
        f"{base}/038/137/000/0000/ingredients_en.1.full.jpg"
    )
    assert image_url("20000000", "ingredients", "2") == f"{base}/20000000/ingredients.2.full.jpg"
