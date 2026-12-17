# ruff: noqa: E501
"""OCR 정답 만들기 (Phase 06 U7). `draft`만 유료 API를 부른다.

uv run python scripts/ocr_gold.py pick                      # 작업 시간을 잴 dev 3장
uv run python scripts/ocr_gold.py draft --ids ... --confirm-large-model --max-cost 0.6
uv run python scripts/ocr_gold.py review --ids ...          # 불일치 질문과 위치 그림 (로컬)
uv run python scripts/ocr_gold.py record --answers <json>   # 사용자가 고른 답만 기록
"""

import argparse
import csv
import json
import random
import time
from pathlib import Path

from PIL import Image, ImageDraw

from flipfact import config
from flipfact.agent.prompts import load_prompt
from flipfact.clients.ocr_rapidocr import RapidOcrEngine
from flipfact.clients.vision_llm import AnthropicVision, MeteredVision, OpenAIVision
from flipfact.eval.ocr_gold import Draft, align, draft_images, ingredient_names, locate_line
from flipfact.ingest.manifest import sha256_file
from flipfact.ingest.ocr_manifest import read_image_manifest
from flipfact.ingest.ocr_split import read_split
from flipfact.observability.cost import BudgetGuard, CostMeter
from flipfact.ocr.preprocess import limit_long_edge, load_image, to_jpeg_bytes

EVAL_DIR = Path("data/eval")
WORK_DIR = Path("data/processed/ocr_gold")  # 사람이 볼 그림과 질문 (gitignore)
DECISIONS_PATH = Path("data/manual/ocr_gold_decisions.csv")
DECISION_FIELDS = (
    "image_id",
    "item",
    "kind",
    "value",
    "draft_openai",
    "draft_anthropic",
    "seconds",
)
PROMPT_NAME = "ocr_transcribe_v1"


def rows_by_id() -> dict:
    return {r.image_id: r for r in read_image_manifest(config.OCR_IMAGES_MANIFEST_PATH)}


def image_paths(ids: list[str]) -> dict[str, Path]:
    rows = rows_by_id()
    by_hash = {sha256_file(p): p for p in config.OCR_IMAGE_DIR.glob("*.jpg")}
    return {i: by_hash[rows[i].sha256] for i in ids}


def split_of(image_id: str) -> str:
    return "dev" if image_id in read_split(EVAL_DIR, "dev") else "test"


def drafts_path(split: str) -> Path:
    return EVAL_DIR / split / "ocr_gold_drafts.jsonl"


def read_drafts() -> list[Draft]:
    return [
        Draft.model_validate_json(line)
        for split in ("dev", "test")
        if drafts_path(split).exists()
        for line in drafts_path(split).read_text(encoding="utf-8").splitlines()
    ]


def pick() -> None:
    rows = rows_by_id()
    dev = [rows[i] for i in read_split(EVAL_DIR, "dev") if rows[i].source == "real"]
    rng = random.Random(config.OCR_SPLIT_SEED)
    ids = []
    for stratum, count in (("ko", 1), ("latin", 2)):
        ids += rng.sample(sorted(r.image_id for r in dev if r.stratum == stratum), count)
    for i in ids:
        print(i, rows[i].width, rows[i].height, rows[i].tags)


def draft(ids: list[str], max_cost: float, confirm: bool) -> None:
    settings = config.get_settings()
    meter = CostMeter(f"ocr-gold-{time.strftime('%Y%m%d-%H%M%S')}", config.LLM_CALL_LOG_PATH)
    guard = BudgetGuard(max_cost)
    makers = {
        "openai": (OpenAIVision, settings.openai_vision_model, settings.openai_api_key),
        "anthropic": (AnthropicVision, config.OCR_GOLD_ANTHROPIC_MODEL, settings.anthropic_api_key),
    }
    clients = {
        vendor: MeteredVision(
            cls(model, api_key=key, confirm_large_model=confirm), meter, guard, node="ocr_gold"
        )
        for vendor, (cls, model, key) in makers.items()
    }
    images = []
    for image_id, path in image_paths(ids).items():
        small = limit_long_edge(load_image(path), config.OCR_VISION_MAX_EDGE_PX)
        images.append((image_id, to_jpeg_bytes(small, quality=config.OCR_JPEG_QUALITY), small.size))

    def save(record: Draft) -> None:
        path = drafts_path(split_of(record.image_id))
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(record.model_dump(), ensure_ascii=False) + "\n")
        print(
            f"{record.image_id} {record.model}: 입력 추정 {record.estimated_input_tokens} / 실제 {record.input_tokens}, "
            f"출력 {record.output_tokens}, ${record.cost_usd:.4f}",
            flush=True,
        )

    done = {(d.image_id, d.vendor) for d in read_drafts()}
    draft_images(images, clients, load_prompt(PROMPT_NAME), done=done, save=save)
    print(f"이번 실행 합계 ${meter.total_usd:.4f}")


def crop(image: Image.Image, box: tuple[int, int, int, int], path: Path) -> None:
    """찾은 줄에 빨간 상자를 치고 앞뒤 두 줄 높이만큼 함께 자른다."""
    marked = image.copy()
    ImageDraw.Draw(marked).rectangle(box, outline=(255, 0, 0), width=max(2, image.width // 500))
    pad = 3 * (box[3] - box[1])
    part = marked.crop(
        (
            max(0, box[0] - pad),
            max(0, box[1] - pad),
            min(image.width, box[2] + pad),
            min(image.height, box[3] + pad),
        )
    )
    if part.width < 1200:
        part = part.resize((1200, round(part.height * 1200 / part.width)), Image.Resampling.LANCZOS)
    part.save(path, quality=92)


def review(ids: list[str]) -> None:
    drafts = {(d.image_id, d.vendor): d for d in read_drafts()}
    engine = RapidOcrEngine(use_cls=False)  # 위치 찾기에만 쓴다. 읽은 글은 사람에게 보여주지 않는다
    rng = random.Random(config.OCR_SPLIT_SEED)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    result = {}
    for image_id, path in image_paths(ids).items():
        image = load_image(path)
        upright = WORK_DIR / f"{image_id}.jpg"
        image.save(upright, quality=95)
        names = {v: ingredient_names(drafts[image_id, v].text) for v in ("openai", "anthropic")}
        segments = align(names["openai"], names["anthropic"])
        lines = engine.lines(image)
        items = []
        for number, s in enumerate(x for x in segments if x.options):
            box = locate_line(lines, [s.before, *s.options, s.after])
            picture = WORK_DIR / f"{image_id}_q{number + 1}.jpg"
            if box:
                crop(image, box, picture)
            order = rng.sample((0, 1), 2)  # 어느 모델의 답인지 가린다
            items.append({
                "item": number + 1, "position": s.position, "before": s.before, "after": s.after,
                "choices": [s.options[i] for i in order], "vendors": [("openai", "anthropic")[i] for i in order],
                "crop": str(picture.resolve()) if box else None,
            })  # fmt: skip
        result[image_id] = {
            "image": str(upright.resolve()), "items": items,
            "counts": {v: len(n) for v, n in names.items()},
            "agreed": sum(len(s.names) for s in segments),
        }  # fmt: skip
        print(
            f"{image_id}: 성분 {result[image_id]['counts']}, 일치 {result[image_id]['agreed']}, 불일치 질문 {len(items)}"
        )
    (WORK_DIR / "review.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def record(answers: Path) -> None:
    """`[{image_id, item, choice: 1|2|"absent"|"unreadable"|"typed", value?, seconds}]`"""
    reviewed = json.loads((WORK_DIR / "review.json").read_text(encoding="utf-8"))
    new = not DECISIONS_PATH.exists()
    with DECISIONS_PATH.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=DECISION_FIELDS, lineterminator="\n")
        if new:
            writer.writeheader()
        for a in json.loads(answers.read_text(encoding="utf-8")):
            item = reviewed[a["image_id"]]["items"][a["item"] - 1]
            drafted = dict(zip(item["vendors"], item["choices"], strict=True))
            choice = a["choice"]
            if choice in (1, 2):
                kind, value = item["vendors"][choice - 1], item["choices"][choice - 1]
            else:
                kind, value = choice, a.get("value", "")
            writer.writerow({
                "image_id": a["image_id"], "item": a["item"], "kind": kind, "value": value,
                "draft_openai": drafted["openai"], "draft_anthropic": drafted["anthropic"], "seconds": a.get("seconds", ""),
            })  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description="OCR 정답")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pick")
    drafting = sub.add_parser("draft")
    drafting.add_argument("--ids", nargs="+", required=True)
    drafting.add_argument("--max-cost", type=float, required=True)
    drafting.add_argument("--confirm-large-model", action="store_true")
    sub.add_parser("review").add_argument("--ids", nargs="+", required=True)
    sub.add_parser("record").add_argument("--answers", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "pick":
        pick()
    elif args.command == "draft":
        draft(args.ids, args.max_cost, args.confirm_large_model)
    elif args.command == "review":
        review(args.ids)
    else:
        record(args.answers)


if __name__ == "__main__":
    main()
