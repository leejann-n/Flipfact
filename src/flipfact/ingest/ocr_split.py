"""OCR 평가 이미지를 dev/test로 나눈다. 정답 작성과 OCR 실행 전에 한 번만 한다 (ADR-028).

실제 사진은 언어 층마다 시드로 섞어 정해진 장수를 dev에 넣는다. 합성 이미지는 원문 제품의
normalize 분할을 따른다. 사진 내용은 보지 않는다.
"""

import random
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path

from flipfact.ingest.ocr_manifest import ImageRow

SPLIT_FILE = "ocr_images.txt"


def split_images(
    rows: Sequence[ImageRow],
    normalize_ids: Mapping[str, set[str]],
    *,
    dev_counts: Mapping[str, int],
    seed: int,
) -> tuple[list[str], list[str]]:
    """(dev 이미지 id, test 이미지 id)."""
    dev: list[str] = []
    test: list[str] = []
    strata: dict[str, list[str]] = defaultdict(list)
    for row in sorted(rows, key=lambda r: r.image_id):
        if row.source == "real":
            strata[row.stratum].append(row.image_id)
        elif row.code in normalize_ids.get("dev", set()):
            dev.append(row.image_id)
        elif row.code in normalize_ids.get("test", set()):
            test.append(row.image_id)
        else:
            raise ValueError(f"{row.image_id}: 원문 제품 {row.code}가 normalize 분할에 없다")
    rng = random.Random(seed)
    for stratum in sorted(strata):
        ids = strata[stratum]
        rng.shuffle(ids)
        dev += ids[: dev_counts[stratum]]
        test += ids[dev_counts[stratum] :]
    return sorted(dev), sorted(test)


def write_split(eval_dir: Path, dev: list[str], test: list[str], header: str) -> None:
    """이미 있으면 거부한다. 한 번 나눈 뒤에는 옮기지 않는다."""
    paths = [eval_dir / split / SPLIT_FILE for split in ("dev", "test")]
    if any(path.exists() for path in paths):
        raise FileExistsError("OCR 분할 파일이 이미 있다")
    for path, ids in zip(paths, (dev, test), strict=True):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(header + "\n" + "\n".join(ids) + "\n", encoding="utf-8", newline="\n")


def read_split(eval_dir: Path, split: str) -> list[str]:
    lines = (eval_dir / split / SPLIT_FILE).read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line and not line.startswith("#")]
