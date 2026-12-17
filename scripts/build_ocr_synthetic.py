# ruff: noqa: E501
"""합성 성분표 이미지를 만들고 사진 매니페스트에 합친다 (Phase 06 U3).

  uv run python scripts/build_ocr_synthetic.py [--font <글꼴 파일>]

원문은 `data/raw/products`(로컬 전용)의 한국어 전성분이고, 기존 normalize dev/test 분할을 따른다.
이미지는 data/processed에 만들고 커밋하지 않는다.
"""

import argparse
from pathlib import Path

from PIL import ImageFont

from flipfact import config
from flipfact.ingest.manifest import sha256_file
from flipfact.ingest.ocr_manifest import ImageRow, read_image_manifest, write_image_manifest
from flipfact.ingest.ocr_synthetic import HEADER, apply_variant, plan_synthetic, render_label
from flipfact.ingest.products import load_available_records


def split_ids(split: str) -> list[str]:
    path = Path("data/eval") / split / "normalize_products.txt"
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line and not line.startswith("#")]


def main() -> None:
    parser = argparse.ArgumentParser(description="합성 성분표 이미지")
    parser.add_argument("--font", type=Path, default=config.OCR_SYNTH_FONT_PATH)
    args = parser.parse_args()
    products = {
        r.product_id: r
        for r in load_available_records(config.RAW_DATA_DIR / "products")
        if r.language == "ko"
    }
    pools = {s: [i for i in split_ids(s) if i in products] for s in ("dev", "test")}
    plan = plan_synthetic(
        pools["dev"], pools["test"], counts=config.OCR_SYNTH_COUNT, seed=config.OCR_SYNTH_SEED
    )
    font = ImageFont.truetype(str(args.font), config.OCR_SYNTH_FONT_SIZE)
    if args.font.name.endswith("-VF.ttf"):
        font.set_variation_by_name("Regular")  # 가변 글꼴의 기본값은 Thin이다
    config.OCR_SYNTH_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for number, spec in enumerate(plan, 1):
        label = render_label(
            HEADER + products[spec.product_id].raw_text,
            font,
            width=config.OCR_SYNTH_WIDTH,
            margin=config.OCR_SYNTH_MARGIN,
        )
        image = apply_variant(label, spec.variant, seed=config.OCR_SYNTH_SEED + number)
        path = config.OCR_SYNTH_DIR / f"s-ko-{number:02d}.png"
        image.save(path)
        rows.append(
            ImageRow(
                image_id=path.stem,
                source="synthetic",
                stratum="ko",
                code=spec.product_id,
                sha256=sha256_file(path),
                width=image.width,
                height=image.height,
                tags=spec.variant,
            )
        )
    real = [r for r in read_image_manifest(config.OCR_IMAGES_MANIFEST_PATH) if r.source == "real"]
    write_image_manifest(real + rows, config.OCR_IMAGES_MANIFEST_PATH)
    print(f"합성 {len(rows)}장, 글꼴 sha256 {sha256_file(args.font)}")


if __name__ == "__main__":
    main()
