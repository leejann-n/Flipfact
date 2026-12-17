"""OCR 평가 이미지 목록. 이미지는 커밋하지 않고 출처·라이선스·sha256만 커밋한다 (ADR-028)."""

import csv
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from flipfact.ingest.manifest import sha256_file
from flipfact.ingest.ocr_select import PoolItem, Screening, Stratum, image_url

PHOTO_LICENSE = "CC BY-SA 3.0"
PRODUCT_BASE = "https://world.openbeautyfacts.org/product"


class ImageRow(BaseModel):
    image_id: str  # `r-ko-01`(실제), `s-ko-01`(합성)
    source: Literal["real", "synthetic"]
    stratum: Stratum
    code: str = ""  # 실제: 바코드. 합성: 원문 제품 id
    image_url: str = ""
    product_url: str = ""  # CC BY-SA 출처 표시
    license: str = ""
    accessed: str = ""
    sha256: str
    width: int = 0
    height: int = 0
    tags: str = ""  # 공백으로 나눈 난이도·변형 태그


def photo_row(
    image_id: str, item: PoolItem, screening: Screening, path: Path, accessed: date
) -> ImageRow:
    return ImageRow(
        image_id=image_id,
        source="real",
        stratum=item.stratum,
        code=item.code,
        image_url=image_url(item.code, item.image_key, item.rev),
        product_url=f"{PRODUCT_BASE}/{item.code}",
        license=PHOTO_LICENSE,
        accessed=accessed.isoformat(),
        sha256=sha256_file(path),
        width=item.width,
        height=item.height,
        tags=" ".join(screening.tags),
    )


def write_image_manifest(rows: Sequence[ImageRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ImageRow.model_fields), lineterminator="\n")
        writer.writeheader()
        writer.writerows(row.model_dump() for row in rows)


def read_image_manifest(path: Path) -> list[ImageRow]:
    with path.open(encoding="utf-8", newline="") as handle:
        return [ImageRow(**row) for row in csv.DictReader(handle)]
