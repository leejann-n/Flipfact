"""OCR 평가 이미지의 dev/test 분할 (ADR-028 6항과 변경)."""

from collections import Counter
from pathlib import Path

import pytest

from flipfact import config
from flipfact.ingest.ocr_manifest import ImageRow, read_image_manifest
from flipfact.ingest.ocr_split import read_split, split_images, write_split

EVAL_DIR = Path("data/eval")


def _real(image_id: str, stratum: str) -> ImageRow:
    return ImageRow(image_id=image_id, source="real", stratum=stratum, sha256="0")


def _synthetic(image_id: str, code: str) -> ImageRow:
    return ImageRow(image_id=image_id, source="synthetic", stratum="ko", code=code, sha256="0")


def _normalize_ids(split: str) -> set[str]:
    lines = (EVAL_DIR / split / "normalize_products.txt").read_text(encoding="utf-8").splitlines()
    return {line for line in lines if line and not line.startswith("#")}


ROWS = [_real(f"r-ko-{n}", "ko") for n in range(4)] + [
    _real(f"r-la-{n}", "latin") for n in range(5)
]


def test_real_images_are_split_per_stratum_with_the_given_dev_counts() -> None:
    dev, test = split_images(ROWS, {}, dev_counts={"ko": 2, "latin": 3}, seed=1)

    assert Counter(i[:4] for i in dev) == {"r-ko": 2, "r-la": 3}
    assert Counter(i[:4] for i in test) == {"r-ko": 2, "r-la": 2}
    assert not set(dev) & set(test)
    assert (dev, test) == split_images(
        list(reversed(ROWS)), {}, dev_counts={"ko": 2, "latin": 3}, seed=1
    )


def test_synthetic_images_follow_the_split_of_their_source_product() -> None:
    rows = [_synthetic("s-1", "p-dev"), _synthetic("s-2", "p-test")]

    dev, test = split_images(rows, {"dev": {"p-dev"}, "test": {"p-test"}}, dev_counts={}, seed=1)

    assert (dev, test) == (["s-1"], ["s-2"])


def test_synthetic_image_of_an_unsplit_product_is_rejected() -> None:
    with pytest.raises(ValueError):
        split_images(
            [_synthetic("s-1", "nope")], {"dev": set(), "test": set()}, dev_counts={}, seed=1
        )


def test_split_files_round_trip_and_are_never_overwritten(tmp_path: Path) -> None:
    write_split(tmp_path, ["a"], ["b"], "# 머리말")

    assert (read_split(tmp_path, "dev"), read_split(tmp_path, "test")) == (["a"], ["b"])
    with pytest.raises(FileExistsError):
        write_split(tmp_path, ["c"], ["d"], "# 머리말")


def test_committed_split_matches_the_manifest_without_leakage() -> None:
    rows = read_image_manifest(config.OCR_IMAGES_MANIFEST_PATH)
    dev, test = read_split(EVAL_DIR, "dev"), read_split(EVAL_DIR, "test")
    normalize = {s: _normalize_ids(s) for s in ("dev", "test")}

    assert not set(dev) & set(test)
    assert sorted(dev + test) == sorted(r.image_id for r in rows)
    assert (dev, test) == split_images(
        rows, normalize, dev_counts=config.OCR_DEV_COUNT, seed=config.OCR_SPLIT_SEED
    )
    codes = {
        s: {r.code for r in rows if r.image_id in ids} for s, ids in (("dev", dev), ("test", test))
    }
    assert not codes["dev"] & codes["test"]
    real = {s: Counter(r.stratum for r in rows if r.image_id in ids and r.source == "real")
            for s, ids in (("dev", dev), ("test", test))}  # fmt: skip
    assert real == {"dev": {"ko": 6, "latin": 11}, "test": {"ko": 6, "latin": 7}}
