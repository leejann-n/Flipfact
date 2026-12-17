"""OCR 실제 사진 선정 (ADR-028과 2026-12-17 변경). 순서는 시드로, 제외는 사람 눈의 선별로 정한다.

선별 결과(`data/manual/ocr_screening.csv`)가 같으면 고른 사진도 같다. 순서에서 아직 선별하지 않은
사진이 앞에 남아 있으면 선정은 끝난 것이 아니다.
"""

import csv
import random
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from flipfact import config
from flipfact.ingest import obf

Stratum = Literal["ko", "latin"]
SCREENING_COLUMNS = ("code", "stratum", "decision", "reason", "tags")
IMAGE_BASE = "https://images.openbeautyfacts.org/images/products"


class PoolItem(BaseModel):
    code: str
    stratum: Stratum
    lang: str
    image_key: str
    rev: str
    width: int
    height: int
    brand: str


class Screening(BaseModel):
    code: str
    stratum: Stratum
    decision: Literal["include", "exclude"]
    reason: str = ""
    tags: tuple[str, ...] = ()  # curved, small_text, glare


class WalkResult(BaseModel):
    selected: list[PoolItem]
    queue: list[PoolItem]  # 선별해야 하는 다음 사진들 (순서대로)
    complete: bool


def _korean_item(record: dict[str, Any]) -> PoolItem | None:
    code = str(record.get("code") or "")
    images = obf.selected_images(record)
    if not code or not images:
        return None
    if "ko" not in images and not code.startswith(obf.KOREA_BARCODE_PREFIX):
        return None
    for lang in obf.language_order(record, images):
        image_key, info = images[lang]
        size = obf.full_size(info)
        if size and max(size) >= config.OCR_MIN_LONG_EDGE_PX and info.get("rev"):
            return PoolItem(
                code=code,
                stratum="ko",
                lang=lang,
                image_key=image_key,
                rev=str(info["rev"]),
                width=size[0],
                height=size[1],
                brand=obf.brand_of(record),
            )
    return None


def korean_pool(records: Iterable[dict[str, Any]]) -> list[PoolItem]:
    """`ko` 태그 또는 880 바코드. 성분 텍스트는 요구하지 않는다."""
    return [item for record in records if (item := _korean_item(record))]


def latin_pool(records: Iterable[dict[str, Any]]) -> list[PoolItem]:
    """ADR-028 2항 조건을 만족하고 참고 텍스트가 라틴 문자인 사진."""
    pool = []
    for record in records:
        found = obf.candidate_from_record(record)
        if found and obf.classify_script(found.reference_text) == "latin":
            fields = found.model_dump(include=set(PoolItem.model_fields))
            pool.append(PoolItem(stratum="latin", **fields))
    return pool


def seeded_order(pool: Sequence[PoolItem], seed: int) -> list[PoolItem]:
    ordered = sorted(pool, key=lambda item: item.code)
    random.Random(seed).shuffle(ordered)
    return ordered


def walk(
    order: Sequence[PoolItem],
    screening: Mapping[tuple[str, str], Screening],
    *,
    quota: int,
    brand_counts: dict[str, int],
    batch: int = 1,
) -> WalkResult:
    """순서를 위에서부터 내려가며 채운다. `brand_counts`는 층을 넘어 이어 쓰며 갱신한다."""
    selected: list[PoolItem] = []
    queue: list[PoolItem] = []
    for item in order:
        if len(selected) >= quota or len(queue) >= batch:
            break
        if item.brand and brand_counts.get(item.brand, 0) >= config.OCR_BRAND_CAP:
            continue
        decision = screening.get((item.code, item.stratum))
        if decision is None:
            queue.append(item)
        elif decision.decision == "include":
            selected.append(item)
            if item.brand:
                brand_counts[item.brand] = brand_counts.get(item.brand, 0) + 1
    return WalkResult(selected=selected, queue=queue, complete=len(selected) >= quota and not queue)


def read_screening(path: Path) -> dict[tuple[str, str], Screening]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as handle:
        rows = [
            Screening(**{**row, "tags": tuple(row["tags"].split())})
            for row in csv.DictReader(handle)
        ]
    return {(row.code, row.stratum): row for row in rows}


def write_screening(rows: Sequence[Screening], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SCREENING_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({**row.model_dump(), "tags": " ".join(row.tags)})


def image_url(code: str, image_key: str, rev: str) -> str:
    """원본 크기 사진의 주소. 8자리를 넘는 바코드는 13자리로 채워 3/3/3/나머지로 나눈다."""
    if len(code) > 8:
        padded = code.zfill(13)
        code = f"{padded[:3]}/{padded[3:6]}/{padded[6:9]}/{padded[9:]}"
    return f"{IMAGE_BASE}/{code}/{image_key}.{rev}.full.jpg"
