# ruff: noqa: E501  (한국어 설명 줄 길이)
"""OCR 평가용 성분표 사진 수집 (ADR-028). 사용법:
  uv run python scripts/collect_ocr_photos.py fetch-export   # Open Beauty Facts 내보내기 파일을 받고 해시를 기록한다
  uv run python scripts/collect_ocr_photos.py candidates     # 후보를 추려 언어별 수를 보고한다 (사진은 받지 않는다)
  uv run python scripts/collect_ocr_photos.py queue --stratum ko --sheets DIR   # 다음에 선별할 사진을 받아 모아보기를 만든다
  uv run python scripts/collect_ocr_photos.py decide --stratum ko --sheets DIR --include "1 3:curved+glare" --exclude "2:no_korean"
  uv run python scripts/collect_ocr_photos.py select         # 두 층이 다 차면 매니페스트를 쓴다
robots.txt가 막는 URL은 받지 않는다.
"""

import argparse
import json
from collections import Counter
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from flipfact import config
from flipfact.clients.web_pages import WebPageClient
from flipfact.eval.normalize import configure_utf8_output
from flipfact.ingest.manifest import sha256_file, write_manifest
from flipfact.ingest.obf import ObfSummary, export_manifest_row, read_export, summarize
from flipfact.ingest.ocr_manifest import photo_row, write_image_manifest
from flipfact.ingest.ocr_select import (
    PoolItem,
    Screening,
    Stratum,
    image_url,
    korean_pool,
    latin_pool,
    read_screening,
    seeded_order,
    walk,
    write_screening,
)

EXPORT_NAME = "openbeautyfacts-products.jsonl.gz"
CANDIDATES_PATH = Path("data/processed/ocr_candidates.json")  # gitignore
TOP_LANGS = 8


def latest_export() -> Path:
    found = sorted(config.OCR_RAW_DIR.glob(f"*/{EXPORT_NAME}"))
    if not found:
        raise SystemExit("내보내기 파일이 없다. fetch-export를 먼저 실행한다.")
    return found[-1]


def fetch_export() -> None:
    path = config.OCR_RAW_DIR / date.today().strftime("%Y%m%d") / EXPORT_NAME
    if not path.exists():
        WebPageClient().download(config.OBF_EXPORT_URL, path)
    row = export_manifest_row(path, config.RAW_DATA_DIR)
    write_manifest([row], config.OCR_SOURCES_MANIFEST_PATH)
    print(f"{row.path} {row.size_bytes:,} bytes sha256={row.sha256}")


def _top(counts: dict[str, int]) -> str:
    ordered = Counter(counts).most_common()
    shown = ", ".join(f"{k} {v}" for k, v in ordered[:TOP_LANGS])
    rest = sum(v for _, v in ordered[TOP_LANGS:])
    return f"{shown}, 그 밖 {rest}" if rest else shown


def report(summary: ObfSummary) -> None:
    korea = summary.korea_barcode_candidates
    ko_tagged = [c for c in summary.candidates if c.lang == "ko"]
    print(
        f"전체 레코드 {summary.records:,}, 성분표 사진이 있는 제품 {summary.with_ingredient_image:,}"
    )
    print(f"조건 전, 언어별 성분표 사진: {_top(summary.image_lang_all)}")
    print(
        f"후보 {len(summary.candidates):,} (제품당 1장), 브랜드 {len({c.brand for c in summary.candidates if c.brand}):,}"
    )
    print(f"  사진 언어 태그: {_top(summary.eligible_lang)}")
    print(f"  참고 텍스트 문자: {_top(summary.eligible_script)}")
    print("한국어 관련 신호")
    print(
        f"  사진 언어 태그가 ko: 조건 전 {summary.image_lang_all.get('ko', 0)}, 후보 {len(ko_tagged)}"
    )
    print(f"  성분 텍스트에 한글이 있는 제품(성분표 사진 보유): {summary.hangul_text_with_image}")
    print(
        f"  880 바코드: 사진 보유 {summary.korea_barcode_with_image}, 후보 {len(korea)}, "
        f"후보의 언어 태그: {_top(Counter(c.lang for c in korea)) or '없음'}"
    )


def candidates() -> None:
    path = latest_export()
    summary = summarize(read_export(path))
    CANDIDATES_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "export": path.as_posix(),
        "export_sha256": sha256_file(path),
        "candidates": [c.model_dump() for c in summary.candidates],
    }
    CANDIDATES_PATH.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    report(summary)


QUEUE_BATCH = 32
SHEET_CELL = 900  # 모아보기 한 칸(px). 2x2
QUEUE_NAME = "queue.json"


def image_path(item: PoolItem) -> Path:
    return config.OCR_IMAGE_DIR / f"{item.code}_{item.image_key}.{item.rev}.jpg"


def orders() -> dict[Stratum, list[PoolItem]]:
    """층별 선별 순서. 내보내기를 한 번 읽어 data/processed에 남겨 둔다."""
    export = latest_export()
    cache = Path("data/processed/ocr_orders.json")
    key = sha256_file(export)
    if cache.exists():
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if saved["export_sha256"] == key:
            return {s: [PoolItem(**i) for i in saved[s]] for s in ("ko", "latin")}
    records = list(read_export(export))
    built = {
        "ko": seeded_order(korean_pool(records), config.OCR_SELECT_SEED),
        "latin": seeded_order(latin_pool(records), config.OCR_SELECT_SEED),
    }
    cache.parent.mkdir(parents=True, exist_ok=True)
    payload = {"export_sha256": key, **{s: [i.model_dump() for i in v] for s, v in built.items()}}
    cache.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return built


def selection(batch: int = 1) -> dict:
    """한국어 층을 먼저 채우고, 고른 제품과 브랜드 수를 라틴 층에 넘긴다."""
    screening = read_screening(config.OCR_SCREENING_PATH)
    brands: dict[str, int] = {}
    built = orders()
    results = {}
    taken: set[str] = set()
    for stratum in ("ko", "latin"):
        order = [i for i in built[stratum] if i.code not in taken]
        results[stratum] = walk(
            order, screening, quota=config.OCR_QUOTA[stratum], brand_counts=brands, batch=batch
        )
        taken |= {i.code for i in results[stratum].selected}
    return results


def make_sheets(items: list[PoolItem], directory: Path, stratum: str) -> int:
    font = ImageFont.load_default(size=44)
    cell, per_sheet = SHEET_CELL, 4
    for start in range(0, len(items), per_sheet):
        sheet = Image.new("RGB", (cell * 2, cell * 2), "white")
        draw = ImageDraw.Draw(sheet)
        for j, item in enumerate(items[start : start + per_sheet]):
            x, y = (j % 2) * cell, (j // 2) * cell
            with Image.open(image_path(item)) as image:
                thumb = image.convert("RGB")
            thumb.thumbnail((cell - 10, cell - 10))
            sheet.paste(thumb, (x + 5, y + 5))
            draw.rectangle([x, y, x + 80, y + 52], fill="red")
            draw.text((x + 10, y), str(start + j + 1), font=font, fill="white")
        sheet.save(directory / f"{stratum}-{start // per_sheet + 1}.jpg", quality=92)
    return (len(items) + per_sheet - 1) // per_sheet


def queue(stratum: Stratum, directory: Path) -> None:
    result = selection(QUEUE_BATCH)[stratum]
    print(
        f"{stratum}: 고름 {len(result.selected)}/{config.OCR_QUOTA[stratum]}, 완료={result.complete}"
    )
    if not result.queue:
        return
    client = WebPageClient()
    ready = []
    for item in result.queue:
        if not image_path(item).exists():
            try:
                client.download(image_url(item.code, item.image_key, item.rev), image_path(item))
            except Exception as error:  # 받지 못한 사진은 이유를 남겨 제외한다
                record(
                    [
                        Screening(
                            code=item.code,
                            stratum=stratum,
                            decision="exclude",
                            reason=f"download_failed:{type(error).__name__}",
                        )
                    ]
                )
                continue
        ready.append(item)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / QUEUE_NAME).write_text(json.dumps([i.code for i in ready]), encoding="utf-8")
    print(f"{len(ready)}장, 모아보기 {make_sheets(ready, directory, stratum)}장: {directory}")


def record(rows: list[Screening]) -> None:
    existing = read_screening(config.OCR_SCREENING_PATH)
    existing.update({(r.code, r.stratum): r for r in rows})
    write_screening(list(existing.values()), config.OCR_SCREENING_PATH)


def decide(stratum: Stratum, directory: Path, include: str, exclude: str) -> None:
    """include는 `번호[:태그+태그]`, exclude는 `번호:이유`를 공백으로 나눈다."""
    codes = json.loads((directory / QUEUE_NAME).read_text(encoding="utf-8"))
    rows = []
    for decision, spec in (("include", include), ("exclude", exclude)):
        for part in spec.split():
            number, _, detail = part.partition(":")
            extra = {"tags": tuple(detail.split("+")) if detail else ()}
            if decision == "exclude":
                extra = {"reason": detail}
            rows.append(
                Screening(code=codes[int(number) - 1], stratum=stratum, decision=decision, **extra)
            )
    record(rows)
    print(f"기록 {len(rows)}건")


def select() -> None:
    results = selection()
    for stratum, result in results.items():
        print(
            f"{stratum}: {len(result.selected)}/{config.OCR_QUOTA[stratum]}, 완료={result.complete}"
        )
    if not all(r.complete for r in results.values()):
        raise SystemExit("선별이 끝나지 않았다. queue와 decide를 더 실행한다.")
    screening = read_screening(config.OCR_SCREENING_PATH)
    rows = [
        photo_row(
            f"r-{stratum}-{n:02d}",
            item,
            screening[(item.code, stratum)],
            image_path(item),
            date.today(),
        )
        for stratum, result in results.items()
        for n, item in enumerate(result.selected, 1)
    ]
    write_image_manifest(rows, config.OCR_IMAGES_MANIFEST_PATH)
    tags = Counter(t for row in rows for t in row.tags.split())
    print(f"매니페스트 {len(rows)}행, 태그 {dict(tags)}")


def main() -> None:
    configure_utf8_output()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "command", choices=("fetch-export", "candidates", "queue", "decide", "select")
    )
    parser.add_argument("--stratum", choices=("ko", "latin"))
    parser.add_argument("--sheets", type=Path, help="모아보기를 둘 폴더")
    parser.add_argument("--include", default="")
    parser.add_argument("--exclude", default="")
    args = parser.parse_args()
    if args.command in ("queue", "decide") and not (args.stratum and args.sheets):
        parser.error("--stratum과 --sheets가 필요하다")
    if args.command == "queue":
        queue(args.stratum, args.sheets)
    elif args.command == "decide":
        decide(args.stratum, args.sheets, args.include, args.exclude)
    else:
        {"fetch-export": fetch_export, "candidates": candidates, "select": select}[args.command]()


if __name__ == "__main__":
    main()
