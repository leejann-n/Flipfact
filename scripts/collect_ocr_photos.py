# ruff: noqa: E501  (한국어 설명 줄 길이)
"""OCR 평가용 성분표 사진 수집 (ADR-028). 사용법:
  uv run python scripts/collect_ocr_photos.py fetch-export   # Open Beauty Facts 내보내기 파일을 받고 해시를 기록한다
  uv run python scripts/collect_ocr_photos.py candidates     # 후보를 추려 언어별 수를 보고한다 (사진은 받지 않는다)
robots.txt가 막는 URL은 받지 않는다.
"""

import argparse
import json
from collections import Counter
from datetime import date
from pathlib import Path

from flipfact import config
from flipfact.clients.web_pages import WebPageClient
from flipfact.eval.normalize import configure_utf8_output
from flipfact.ingest.manifest import sha256_file, write_manifest
from flipfact.ingest.obf import ObfSummary, export_manifest_row, read_export, summarize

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


def main() -> None:
    configure_utf8_output()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("command", choices=("fetch-export", "candidates"))
    args = parser.parse_args()
    {"fetch-export": fetch_export, "candidates": candidates}[args.command]()


if __name__ == "__main__":
    main()
