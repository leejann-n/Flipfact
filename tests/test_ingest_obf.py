"""Open Beauty Facts 내보내기에서 OCR 사진 후보를 고르는 규칙 (ADR-028).

레코드 모양은 2026-12-17 내보내기 파일의 두 가지 이미지 형식을 본떠 만든 가짜다.
"""

import gzip
import json
from pathlib import Path

from flipfact import config
from flipfact.ingest.obf import (
    candidate_from_record,
    classify_script,
    export_manifest_row,
    read_export,
    summarize,
)

FIVE = "Aqua, Glycerin, Niacinamide, Panthenol, Phenoxyethanol"
KO_FIVE = "정제수, 글리세린, 나이아신아마이드, 판테놀, 페녹시에탄올"


def _image(w: int = 1200, h: int = 800, rev: str | int = "7") -> dict:
    return {"rev": rev, "imgid": "2", "sizes": {"full": {"w": w, "h": h}}}


def _new(code: str = "3000000000001", lang: str = "fr", texts=None, images=None) -> dict:
    """새 형식: images.selected.ingredients.<언어>"""
    images = images or {"fr": _image(rev=23)}
    return {
        "code": code,
        "lang": lang,
        "brands": "Some Brand",
        "brands_tags": ["xx:some-brand"],
        "product_name": "Cream",
        "images": {"uploaded": {}, "selected": {"ingredients": images}},
        **{f"ingredients_text_{k}": v for k, v in (texts or {"fr": FIVE}).items()},
    }


def _old(code: str = "3000000000002", lang: str = "en", texts=None, images=None) -> dict:
    """옛 형식: images.ingredients_<언어>"""
    images = images or {"ingredients_en": _image()}
    return {
        "code": code,
        "lang": lang,
        "brands": "Other",
        "images": {"1": {"sizes": {}}, "front_en": _image(), **images},
        **{f"ingredients_text_{k}": v for k, v in (texts or {"en": FIVE}).items()},
    }


def test_new_schema_record_becomes_a_candidate() -> None:
    found = candidate_from_record(_new())

    assert found is not None
    assert (found.code, found.lang, found.image_key, found.rev) == (
        "3000000000001",
        "fr",
        "ingredients_fr",
        "23",
    )
    assert (found.width, found.height) == (1200, 800)
    assert found.brand == "xx:some-brand"
    assert found.reference_text == FIVE


def test_old_schema_record_becomes_a_candidate() -> None:
    found = candidate_from_record(_old())

    assert found is not None
    assert (found.lang, found.image_key, found.rev, found.brand) == (
        "en",
        "ingredients_en",
        "7",
        "other",
    )


def test_image_without_language_suffix_uses_the_product_language() -> None:
    record = _old(lang="ko", texts={"ko": KO_FIVE}, images={"ingredients": _image()})

    found = candidate_from_record(record)

    assert found is not None
    assert (found.lang, found.image_key) == ("ko", "ingredients")


def test_language_preference_is_korean_then_product_language_then_english() -> None:
    images = {"de": _image(), "en": _image(), "fr": _image(), "ko": _image()}
    texts = {"de": FIVE, "en": FIVE, "fr": FIVE, "ko": KO_FIVE}

    def chosen(*langs: str) -> str:
        record = _new(
            lang="fr",
            images={k: images[k] for k in langs},
            texts={k: texts[k] for k in langs},
        )
        return candidate_from_record(record).lang

    assert chosen("de", "en", "fr", "ko") == "ko"
    assert chosen("de", "en", "fr") == "fr"
    assert chosen("de", "en") == "en"
    assert chosen("de") == "de"


def test_a_language_that_fails_the_conditions_is_skipped_for_the_next_one() -> None:
    record = _new(
        lang="fr",
        images={"ko": _image(w=200, h=100), "fr": _image()},
        texts={"ko": KO_FIVE, "fr": FIVE},
    )

    assert candidate_from_record(record).lang == "fr"


def test_records_that_fail_the_conditions_are_dropped() -> None:
    assert candidate_from_record(_new(texts={"en": FIVE})) is None  # 같은 언어 텍스트 없음
    assert candidate_from_record(_new(texts={"fr": "Aqua, Glycerin, Parfum, CI 1"})) is None
    assert candidate_from_record(_new(images={"fr": _image(w=499, h=300)})) is None
    assert candidate_from_record(_new(images={"fr": {"rev": "1", "sizes": {}}})) is None
    assert candidate_from_record({"code": "1", "images": None}) is None
    assert candidate_from_record(_new(code="")) is None


def test_long_edge_exactly_at_the_minimum_and_string_sizes_are_accepted() -> None:
    record = _new(images={"fr": {"rev": "1", "sizes": {"full": {"w": "300", "h": "500"}}}})

    assert candidate_from_record(record).height == 500


def test_classify_script() -> None:
    assert classify_script(KO_FIVE) == "hangul"
    assert classify_script(FIVE) == "latin"
    assert classify_script("Вода, глицерин, пантенол") == "other"
    assert classify_script("정제수, Water, Glycerin, Butylene Glycol") == "latin"
    assert classify_script("1234, 5678") == "other"


def test_summary_counts_languages_and_korean_signals() -> None:
    records = [
        _new(),
        _old(),
        _new(code="8800000000001", lang="ko", images={"ko": _image()}, texts={"ko": KO_FIVE}),
        _new(code="8800000000002", lang="en", images={"en": _image(w=100, h=100)}),
        {"code": "3", "images": None},
    ]

    summary = summarize(records)

    assert summary.records == 5
    assert summary.with_ingredient_image == 4
    assert len(summary.candidates) == 3
    assert summary.image_lang_all == {"fr": 1, "en": 2, "ko": 1}
    assert summary.eligible_lang == {"fr": 1, "en": 1, "ko": 1}
    assert summary.eligible_script == {"latin": 2, "hangul": 1}
    assert summary.korea_barcode_with_image == 2
    assert [c.code for c in summary.korea_barcode_candidates] == ["8800000000001"]
    assert summary.hangul_text_with_image == 1


def test_read_export_reads_gzipped_json_lines(tmp_path: Path) -> None:
    path = tmp_path / "x.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps({"code": "1"}) + "\n\n" + json.dumps({"code": "2"}) + "\n")

    assert [r["code"] for r in read_export(path)] == ["1", "2"]


def test_export_manifest_row_records_hash_source_and_license(tmp_path: Path) -> None:
    path = tmp_path / "obf" / "20261217" / "openbeautyfacts-products.jsonl.gz"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"abc")

    row = export_manifest_row(path, tmp_path)

    assert row.path == "obf/20261217/openbeautyfacts-products.jsonl.gz"
    assert row.snapshot_date == "20261217"
    assert row.sha256 == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert row.size_bytes == 3
    assert row.retrieved_from == config.OBF_EXPORT_URL
    assert "ODbL" in row.license_checked and "CC BY-SA 3.0" in row.license_checked
