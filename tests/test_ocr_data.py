"""OCR 정답·결과 읽기와 조건별 채점."""

from pathlib import Path

from flipfact.eval.ocr_data import (
    append_prediction,
    evaluate_conditions,
    gold_items,
    read_predictions,
)
from flipfact.eval.ocr_gold import align
from flipfact.eval.ocr_runs import Prediction, StoredOcr
from flipfact.ingest.ocr_manifest import ImageRow


def _prediction(image_id: str, condition: str = "a", text: str = "A") -> Prediction:
    return Prediction(image_id=image_id, condition=condition, text=text,
                      latency_seconds=1.5, input_sha256="x")  # fmt: skip


def _row(image_id: str, source: str, code: str = "") -> ImageRow:
    return ImageRow(image_id=image_id, source=source, stratum="ko", code=code, sha256="0")


def test_predictions_of_synthetic_images_stay_out_of_the_committed_folder(tmp_path: Path) -> None:
    committed, local = tmp_path / "eval", tmp_path / "local"
    for image_id, source in (("r", "real"), ("s", "synthetic")):
        append_prediction(_prediction(image_id), "dev", source, eval_dir=committed, local_dir=local)

    assert (committed / "dev" / "ocr_runs" / "a.jsonl").read_text(encoding="utf-8").count("\n") == 1
    assert (local / "dev" / "a.jsonl").exists()
    found = read_predictions("dev", eval_dir=committed, local_dir=local)
    assert sorted(p.image_id for p in found) == ["r", "s"]


def test_gold_comes_from_silver_labels_or_the_source_text() -> None:
    segments = [s.model_dump() for s in align(["A"], ["A"])]
    rows = [_row("r", "real"), _row("s", "synthetic", "ko-1"), _row("nolabel", "real")]

    golds = gold_items(rows, silver={"r": segments}, products={"ko-1": "정제수, 글리세린"},
                       truncated={"r": ["A"]})  # fmt: skip

    assert set(golds) == {"r", "s"}
    assert golds["r"].truncated == ["A"]
    assert golds["s"].names == ["정제수", "글리세린"]


def test_only_conditions_that_cover_every_gold_image_are_scored() -> None:
    golds = gold_items([_row("r", "real"), _row("q", "real")],
                       silver={k: [s.model_dump() for s in align(["A"], ["A"])] for k in "rq"},
                       products={}, truncated={})  # fmt: skip
    predictions = [_prediction("r"), _prediction("q"), _prediction("r", "a-nocls")]

    scored = evaluate_conditions(golds, predictions, lambda name: name)

    assert list(scored) == ["a"]
    assert scored["a"][0]["real_f1"] == 1.0


def test_stored_text_keeps_the_latency_of_the_first_reading() -> None:
    output = StoredOcr(_prediction("r", text="x, y")).read(None)

    assert (output.text, output.latency_seconds) == ("x, y", 1.5)


def test_synthetic_gold_is_split_the_same_way_as_predictions() -> None:
    rows = [_row("s", "synthetic", "ko-1")]
    text = "정제수, 리모넨*제조과정에 인위적으로 첨가하지 않은 성분"

    gold = gold_items(rows, silver={}, products={"ko-1": text}, truncated={})["s"]

    assert gold.names == ["정제수", "리모넨"]
