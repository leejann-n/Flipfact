"""OCR 평가의 파일 읽기·쓰기와 조건별 채점.

실제 사진의 결과는 `data/eval/<split>/ocr_runs/`에 커밋한다. 합성 이미지의 결과에는 제품 원문이
그대로 담기므로 `data/processed`(gitignore)에 둔다.
"""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from flipfact import config
from flipfact.eval.ocr_gold import Segment
from flipfact.eval.ocr_metrics import Canon, ImageGold, ImageScore, score_image, summarize
from flipfact.eval.ocr_runs import CONDITIONS, Prediction
from flipfact.ingest.manifest import sha256_file
from flipfact.ingest.ocr_manifest import ImageRow, read_image_manifest
from flipfact.ingest.ocr_split import read_split
from flipfact.ingest.products import load_available_records
from flipfact.normalize.parser import parse_ingredients

EVAL_DIR = Path(config.NORMALIZE_EVAL_DIR)


def split_rows(split: str) -> list[ImageRow]:
    rows = {r.image_id: r for r in read_image_manifest(config.OCR_IMAGES_MANIFEST_PATH)}
    return [rows[i] for i in read_split(EVAL_DIR, split)]


def image_paths(rows: Sequence[ImageRow]) -> dict[str, Path]:
    """사진이 매니페스트의 해시와 다르면 오류(합성 이미지를 다시 만들어 달라진 경우 포함)."""
    real = {sha256_file(p): p for p in config.OCR_IMAGE_DIR.glob("*.jpg")}
    paths = {}
    for row in rows:
        if row.source == "real":
            paths[row.image_id] = real[row.sha256]
            continue
        path = config.OCR_SYNTH_DIR / f"{row.image_id}.png"
        if sha256_file(path) != row.sha256:
            raise ValueError(f"{row.image_id}: 합성 이미지가 매니페스트와 다르다")
        paths[row.image_id] = path
    return paths


def _predictions_dir(split: str, source: str, eval_dir: Path, local_dir: Path) -> Path:
    return eval_dir / split / "ocr_runs" if source == "real" else local_dir / split


def append_prediction(
    prediction: Prediction,
    split: str,
    source: str,
    *,
    eval_dir: Path = EVAL_DIR,
    local_dir: Path = config.OCR_RUNS_LOCAL_DIR,
) -> None:
    folder = _predictions_dir(split, source, eval_dir, local_dir)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{prediction.condition}.jsonl").open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(prediction.model_dump(), ensure_ascii=False) + "\n")


def read_predictions(
    split: str, *, eval_dir: Path = EVAL_DIR, local_dir: Path = config.OCR_RUNS_LOCAL_DIR
) -> list[Prediction]:
    return [
        Prediction.model_validate_json(line)
        for source in ("real", "synthetic")
        for path in sorted(_predictions_dir(split, source, eval_dir, local_dir).glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def gold_items(
    rows: Sequence[ImageRow],
    *,
    silver: Mapping[str, list[dict]],
    products: Mapping[str, str],
    truncated: Mapping[str, list[str]],
) -> dict[str, ImageGold]:
    """정답이 있는 이미지만. 실제는 실버 라벨, 합성은 이미지를 만든 원문."""
    golds = {}
    for row in rows:
        common = {"image_id": row.image_id, "source": row.source, "stratum": row.stratum}
        if row.source == "synthetic":
            text = products[row.code]
            names = [t.text for t in parse_ingredients(text)]
            golds[row.image_id] = ImageGold(**common, names=names, truth=text)
        elif row.image_id in silver:
            segments = [Segment.model_validate(s) for s in silver[row.image_id]]
            golds[row.image_id] = ImageGold(
                **common, segments=segments, truncated=truncated.get(row.image_id, [])
            )
    return golds


def _read_rows(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [json.loads(line) for line in lines]


def load_gold(split: str) -> dict[str, ImageGold]:
    records = load_available_records(config.PRODUCTS_RAW_DIR)
    return gold_items(
        split_rows(split),
        silver={
            r["image_id"]: r["segments"] for r in _read_rows(EVAL_DIR / split / "ocr_gold.jsonl")
        },
        products={r.product_id: r.raw_text for r in records},
        truncated={
            r["image_id"]: r["edge_truncated"]
            for r in _read_rows(EVAL_DIR / split / "ocr_gold_ai_read.jsonl")
        },
    )


def evaluate_conditions(
    golds: Mapping[str, ImageGold], predictions: Sequence[Prediction], canon: Canon
) -> dict[str, tuple[dict[str, float | None], list[ImageScore]]]:
    """정답이 있는 이미지를 모두 읽은 조건만 채점한다(빠진 채로 비교하지 않는다)."""
    result = {}
    for name in CONDITIONS:
        found = {p.image_id: p for p in predictions if p.condition == name}
        if golds and golds.keys() <= found.keys():
            scores = [score_image(found[i], golds[i], canon) for i in golds]
            result[name] = (summarize(scores), scores)
    return result
