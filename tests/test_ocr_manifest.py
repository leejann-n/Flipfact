"""OCR 평가 이미지 매니페스트 (ADR-028): 출처·라이선스·해시를 남긴다."""

from datetime import date
from pathlib import Path

from flipfact.ingest.ocr_manifest import (
    ImageRow,
    photo_row,
    read_image_manifest,
    write_image_manifest,
)
from flipfact.ingest.ocr_select import PoolItem, Screening


def test_photo_row_records_source_license_and_hash(tmp_path: Path) -> None:
    item = PoolItem(
        code="8806364069187",
        stratum="ko",
        lang="ko",
        image_key="ingredients_ko",
        rev="4",
        width=10,
        height=20,
        brand="x",
    )
    path = tmp_path / "a.jpg"
    path.write_bytes(b"abc")
    screening = Screening(code=item.code, stratum="ko", decision="include", tags=("curved",))

    row = photo_row("r-ko-01", item, screening, path, date(2026, 12, 17))

    assert (row.image_id, row.source, row.stratum, row.tags) == ("r-ko-01", "real", "ko", "curved")
    assert row.product_url == "https://world.openbeautyfacts.org/product/8806364069187"
    assert row.image_url.endswith("/880/636/406/9187/ingredients_ko.4.full.jpg")
    assert row.license == "CC BY-SA 3.0"
    assert row.accessed == "2026-12-17"
    assert row.sha256 == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_manifest_round_trip(tmp_path: Path) -> None:
    row = ImageRow(image_id="s-01", source="synthetic", stratum="ko", sha256="0" * 64)

    write_image_manifest([row], tmp_path / "m.csv")

    assert read_image_manifest(tmp_path / "m.csv") == [row]
