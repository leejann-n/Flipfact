"""OCR 평가 이미지의 dev/test 분할을 만든다 (Phase 06 U4). 한 번만 실행한다.

uv run python scripts/split_ocr_images.py
"""

from pathlib import Path

from flipfact import config
from flipfact.ingest.ocr_manifest import read_image_manifest
from flipfact.ingest.ocr_split import split_images, write_split

EVAL_DIR = Path("data/eval")


def normalize_ids(split: str) -> set[str]:
    lines = (EVAL_DIR / split / "normalize_products.txt").read_text(encoding="utf-8").splitlines()
    return {line for line in lines if line and not line.startswith("#")}


def main() -> None:
    dev, test = split_images(
        read_image_manifest(config.OCR_IMAGES_MANIFEST_PATH),
        {s: normalize_ids(s) for s in ("dev", "test")},
        dev_counts=config.OCR_DEV_COUNT,
        seed=config.OCR_SPLIT_SEED,
    )
    header = f"# OCR 평가 이미지 분할 (ADR-028, 시드 {config.OCR_SPLIT_SEED}). 옮기지 않는다."
    write_split(EVAL_DIR, dev, test, header)
    print(f"dev {len(dev)}장, test {len(test)}장")


if __name__ == "__main__":
    main()
