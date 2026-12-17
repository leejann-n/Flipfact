"""Open Beauty Facts 내보내기(JSONL)에서 OCR 평가용 성분표 사진 후보를 고른다 (ADR-028).

메타데이터만 본다. 사진은 받지 않는다. 이미지 정보는 두 가지 형식이 섞여 있다.
- 옛 형식: `images.ingredients_<언어>` (언어 표시가 없는 `images.ingredients`도 있다)
- 새 형식: `images.selected.ingredients.<언어>`
"""

import gzip
import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from flipfact import config
from flipfact.ingest.manifest import ManifestRow, sha256_file

Script = Literal["hangul", "latin", "other"]

OBF_LICENSE = (
    "DB ODbL 1.0, 내용 DbCL 1.0, 사진 CC BY-SA 3.0 (openbeautyfacts.org/terms-of-use, 2026-12-17)"
)
KOREA_BARCODE_PREFIX = "880"  # GS1 한국 접두 번호. 제조국이나 라벨 언어를 뜻하지는 않는다
_ITEM_SEPARATOR = re.compile(r"[,，、]")
_HANGUL = re.compile(r"[가-힣]")
_LATIN = re.compile(r"[A-Za-zÀ-ÿ]")
_HANGUL_MAJORITY = 0.3  # 영문 병기가 있어도 한글이 이만큼이면 한국어 성분표로 본다
_LATIN_MAJORITY = 0.8


class ObfCandidate(BaseModel):
    code: str
    lang: str  # 성분표 사진의 언어 태그
    image_key: str  # 이미지 파일 이름의 앞부분 (`ingredients_fr`)
    rev: str
    width: int
    height: int
    brand: str
    product_name: str
    reference_text: str  # OBF 사용자 입력 성분 텍스트. 정답이 아니라 참고값


class ObfSummary(BaseModel):
    records: int = 0
    with_ingredient_image: int = 0
    image_lang_all: dict[str, int] = Field(default_factory=dict)  # 조건을 보기 전 (사진 수)
    eligible_lang: dict[str, int] = Field(default_factory=dict)
    eligible_script: dict[str, int] = Field(default_factory=dict)
    hangul_text_with_image: int = 0  # 성분 텍스트에 한글이 있는 제품
    korea_barcode_with_image: int = 0
    korea_barcode_candidates: list[ObfCandidate] = Field(default_factory=list)
    candidates: list[ObfCandidate] = Field(default_factory=list)


def read_export(path: Path) -> Iterator[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def classify_script(text: str) -> Script:
    hangul, latin = len(_HANGUL.findall(text)), len(_LATIN.findall(text))
    letters = sum(ch.isalpha() for ch in text)
    if letters == 0:
        return "other"
    if hangul / letters >= _HANGUL_MAJORITY:
        return "hangul"
    return "latin" if latin / letters >= _LATIN_MAJORITY else "other"


def _selected_images(record: dict[str, Any]) -> dict[str, tuple[str, dict[str, Any]]]:
    """언어 -> (이미지 키, 이미지 정보). 언어 표시가 없는 사진은 제품의 대표 언어로 본다."""
    images = record.get("images")
    if not isinstance(images, dict):
        return {}
    if "selected" in images:
        selected = (images.get("selected") or {}).get("ingredients") or {}
        return {lang: (f"ingredients_{lang}", info) for lang, info in selected.items()}
    found = {
        key.removeprefix("ingredients_"): (key, info)
        for key, info in images.items()
        if key.startswith("ingredients_")
    }
    main = record.get("lang")
    if "ingredients" in images and main and main not in found:
        found[main] = ("ingredients", images["ingredients"])
    return found


def _full_size(info: dict[str, Any]) -> tuple[int, int] | None:
    full = (info.get("sizes") or {}).get("full") or {}
    try:
        return int(full["w"]), int(full["h"])
    except (KeyError, TypeError, ValueError):
        return None


def _reference_text(record: dict[str, Any], lang: str, image_key: str) -> str:
    text = record.get(f"ingredients_text_{lang}")
    if not text and image_key == "ingredients":
        text = record.get("ingredients_text")
    return (text or "").strip()


def _brand(record: dict[str, Any]) -> str:
    tags = record.get("brands_tags") or []
    raw = tags[0] if tags else (record.get("brands") or "").split(",")[0]
    return raw.strip().lower()


def _language_order(record: dict[str, Any], langs: Iterable[str]) -> list[str]:
    main = record.get("lang")
    preferred = ["ko", main, "en"]
    return sorted(langs, key=lambda x: (preferred.index(x) if x in preferred else 3, x))


def candidate_from_record(record: dict[str, Any]) -> ObfCandidate | None:
    """조건을 만족하는 성분표 사진 하나를 고른다. 없으면 None."""
    code = str(record.get("code") or "")
    if not code:
        return None
    images = _selected_images(record)
    for lang in _language_order(record, images):
        image_key, info = images[lang]
        size = _full_size(info)
        text = _reference_text(record, lang, image_key)
        items = [p for p in _ITEM_SEPARATOR.split(text) if p.strip()]
        if not size or max(size) < config.OCR_MIN_LONG_EDGE_PX or not info.get("rev"):
            continue
        if len(items) < config.OCR_MIN_REFERENCE_ITEMS:
            continue
        return ObfCandidate(
            code=code,
            lang=lang,
            image_key=image_key,
            rev=str(info["rev"]),
            width=size[0],
            height=size[1],
            brand=_brand(record),
            product_name=(record.get("product_name") or "").strip(),
            reference_text=text,
        )
    return None


def summarize(records: Iterable[dict[str, Any]]) -> ObfSummary:
    summary = ObfSummary()
    all_langs: Counter[str] = Counter()
    eligible_langs: Counter[str] = Counter()
    scripts: Counter[str] = Counter()
    for record in records:
        summary.records += 1
        images = _selected_images(record)
        if not images:
            continue
        summary.with_ingredient_image += 1
        all_langs.update(images.keys())
        korea = str(record.get("code") or "").startswith(KOREA_BARCODE_PREFIX)
        summary.korea_barcode_with_image += korea
        texts = (_reference_text(record, lang, key) for lang, (key, _) in images.items())
        summary.hangul_text_with_image += any(_HANGUL.search(t) for t in texts)
        candidate = candidate_from_record(record)
        if candidate is None:
            continue
        summary.candidates.append(candidate)
        eligible_langs[candidate.lang] += 1
        scripts[classify_script(candidate.reference_text)] += 1
        if korea:
            summary.korea_barcode_candidates.append(candidate)
    summary.image_lang_all = dict(all_langs)
    summary.eligible_lang = dict(eligible_langs)
    summary.eligible_script = dict(scripts)
    return summary


def export_manifest_row(path: Path, raw_dir: Path) -> ManifestRow:
    """받은 내보내기 파일의 기록. 받은 날짜는 폴더 이름(YYYYMMDD)이다."""
    return ManifestRow(
        path=path.relative_to(raw_dir).as_posix(),
        source="Open Beauty Facts JSONL export",
        snapshot_date=path.parent.name,
        sha256=sha256_file(path),
        size_bytes=path.stat().st_size,
        retrieved_from=config.OBF_EXPORT_URL,
        license_checked=OBF_LICENSE,
    )
