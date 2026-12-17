# ruff: noqa: E501
"""OCR 정답 만들기 (Phase 06 U7). `draft`만 유료 API를 부른다.

uv run python scripts/ocr_gold.py pick                      # 작업 시간을 잴 dev 3장
uv run python scripts/ocr_gold.py draft --ids ... --confirm-large-model --max-cost 0.6
uv run python scripts/ocr_gold.py review --ids ...          # 불일치 질문과 위치 그림 (로컬)
uv run python scripts/ocr_gold.py record --answers <json>   # 사용자가 고른 답만 기록
uv run python scripts/ocr_gold.py silver --ids ...          # 교차 실버 라벨 정답 (ADR-031, 로컬)
"""

import argparse
import csv
import json
import random
import time
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw

from flipfact import config
from flipfact.agent.prompts import load_prompt
from flipfact.clients.ocr_rapidocr import RapidOcrEngine
from flipfact.clients.vision_llm import AnthropicVision, MeteredVision, OpenAIVision
from flipfact.eval.ocr_gold import (
    Draft,
    align,
    build_gold,
    decision_row,
    draft_images,
    ingredient_names,
    locate_line,
    score_names,
    silver_gaps,
    silver_segments,
)
from flipfact.ingest.manifest import sha256_file
from flipfact.ingest.ocr_manifest import read_image_manifest
from flipfact.ingest.ocr_split import read_split
from flipfact.observability.cost import BudgetGuard, CostMeter
from flipfact.ocr.preprocess import load_image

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
    "source",
    "flags",
)
PROMPT_NAME = "ocr_transcribe_v1"
REVIEWED_MODELS = ("gpt-5.6-luna", config.OCR_GOLD_ANTHROPIC_MODEL)  # AI 판독 답이 가리키는 초안
GOLD_MODELS = {"openai": config.OCR_GOLD_OPENAI_MODEL, "anthropic": config.OCR_GOLD_ANTHROPIC_MODEL}
AI_READ_NAME = "ocr_gold_ai_read.jsonl"  # dev 3장, 실버 라벨과 견줄 기준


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


def read_jsonl(path: Path) -> list[Draft]:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [Draft.model_validate_json(line) for line in lines]


def read_drafts() -> list[Draft]:
    return read_jsonl(drafts_path("dev")) + read_jsonl(drafts_path("test"))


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
        "openai": (OpenAIVision, GOLD_MODELS["openai"], settings.openai_api_key),
        "anthropic": (AnthropicVision, GOLD_MODELS["anthropic"], settings.anthropic_api_key),
    }
    clients = {
        vendor: MeteredVision(
            cls(model, api_key=key, confirm_large_model=confirm), meter, guard, node="ocr_gold"
        )
        for vendor, (cls, model, key) in makers.items()
    }
    images = [(image_id, load_image(path)) for image_id, path in image_paths(ids).items()]

    def save(record: Draft) -> None:
        path = drafts_path(split_of(record.image_id))
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(record.model_dump(), ensure_ascii=False) + "\n")
        print(
            f"{record.image_id} {record.model}: 입력 추정 {record.estimated_input_tokens} / 실제 {record.input_tokens}, "
            f"출력 {record.output_tokens}, ${record.cost_usd:.4f}",
            flush=True,
        )

    def failed(image_id: str, vendor: str, error: Exception) -> None:
        print(f"{image_id} {vendor}: 초안 실패 ({type(error).__name__})", flush=True)

    done = {(d.image_id, d.vendor) for d in read_drafts() if d.model == GOLD_MODELS[d.vendor]}
    prompt = load_prompt(PROMPT_NAME)
    draft_images(images, clients, prompt, done=done, save=save, on_error=failed)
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
            terms = [s.before, *(n for o in s.options for n in ingredient_names(o)), s.after]
            box = locate_line(lines, terms)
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
    """`[{image_id, item, choice: 1|2|"absent"|"unreadable"|"typed", source, value?, flags?}]`"""
    reviewed = json.loads((WORK_DIR / "review.json").read_text(encoding="utf-8"))
    rows = [
        decision_row(a["image_id"], reviewed[a["image_id"]]["items"][a["item"] - 1], a)
        for a in json.loads(answers.read_text(encoding="utf-8"))
    ]  # 한 건이라도 잘못이면 아무것도 쓰지 않는다
    new = not DECISIONS_PATH.exists()
    with DECISIONS_PATH.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=DECISION_FIELDS, lineterminator="\n")
        if new:
            writer.writeheader()
        writer.writerows(rows)


FLAGS_PATH = Path("data/manual/ocr_gold_flags.csv")  # image_id, ingredient, flag, source


def trials_path(split: str) -> Path:
    """초안 모델을 비교하려고 만든 초안. 정답에는 쓰지 않는다."""
    return EVAL_DIR / split / "ocr_gold_model_trials.jsonl"


def trial(
    ids: list[str],
    model: str,
    max_cost: float,
    confirm: bool,
    max_edge: int | None,
    prompt_name: str,
    label: str,
) -> None:
    meter = CostMeter(f"ocr-trial-{time.strftime('%Y%m%d-%H%M%S')}", config.LLM_CALL_LOG_PATH)
    client = OpenAIVision(
        model, api_key=config.get_settings().openai_api_key, confirm_large_model=confirm
    )
    client.max_edge = max_edge or client.max_edge
    clients = {
        label or model: MeteredVision(client, meter, BudgetGuard(max_cost), node="ocr_gold_trial")
    }
    images = [(image_id, load_image(path)) for image_id, path in image_paths(ids).items()]
    path = trials_path("dev")
    if any(split_of(i) != "dev" for i in ids):
        raise ValueError("모델 비교는 dev 사진으로만 한다")
    done = {(d.image_id, d.vendor) for d in read_jsonl(path)}

    def save(record: Draft) -> None:
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(record.model_dump(), ensure_ascii=False) + "\n")
        print(
            f"{record.image_id} {record.model}: 입력 추정 {record.estimated_input_tokens} / 실제 {record.input_tokens}, "
            f"출력 {record.output_tokens}, ${record.cost_usd:.4f}",
            flush=True,
        )

    draft_images(images, clients, load_prompt(prompt_name), done=done, save=save)
    print(f"이번 실행 합계 ${meter.total_usd:.4f}")


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def gold_for(image_id: str) -> tuple[list[str], list[str], set[str]]:
    drafts = {(d.image_id, d.vendor): d.text for d in read_drafts() if d.model in REVIEWED_MODELS}
    segments = align(
        ingredient_names(drafts[image_id, "openai"]),
        ingredient_names(drafts[image_id, "anthropic"]),
    )
    decided = [r for r in read_csv(DECISIONS_PATH) if r["image_id"] == image_id]
    choices = {int(r["item"]) - 1: r["value"] for r in decided}  # 같은 항목은 마지막 답
    flagged = [r["ingredient"] for r in read_csv(FLAGS_PATH) if r["image_id"] == image_id]
    names, truncated = build_gold(segments, choices, flagged)
    return names, truncated, {r["source"] for r in decided}


def gold(ids: list[str]) -> None:
    """확정한 답으로 정답 파일을 만든다. 두 초안이 일치한 성분은 아직 감사하지 않았다."""
    for split in ("dev", "test"):
        chosen = [i for i in ids if split_of(i) == split]
        if not chosen:
            continue
        path = EVAL_DIR / split / AI_READ_NAME
        old = (
            {
                r["image_id"]: r
                for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())
            }
            if path.exists()
            else {}
        )
        for image_id in chosen:
            names, truncated, sources = gold_for(image_id)
            old[image_id] = {"image_id": image_id, "names": names, "edge_truncated": truncated,
                             "sources": sorted(sources), "audited": False}  # fmt: skip
            print(f"{image_id}: 성분 {len(names)}, 잘림 {len(truncated)}, 출처 {sorted(sources)}")
        path.write_text(
            "".join(json.dumps(old[i], ensure_ascii=False) + "\n" for i in sorted(old)),
            encoding="utf-8",
            newline="\n",
        )


def silver(ids: list[str]) -> None:
    """두 정답 모델이 똑같이 읽은 성분만 정답으로 쓴다. 후보(RapidOCR, Haiku) 결과는 읽지 않는다."""
    drafts = {(d.image_id, d.model): d for d in read_drafts()}
    reference = {
        r["image_id"]: r
        for split in ("dev", "test")
        if (path := EVAL_DIR / split / AI_READ_NAME).exists()
        for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())
    }
    for split in ("dev", "test"):
        rows = []
        for image_id in sorted(i for i in ids if split_of(i) == split):
            pair = [drafts.get((image_id, GOLD_MODELS[v])) for v in ("openai", "anthropic")]
            if None in pair:
                print(f"{image_id}: 초안이 모자라 뺀다")
                continue
            segments = silver_segments(*pair)
            agreed = sum(s.options is None for s in segments)
            disputed = len(segments) - agreed
            rows.append({"image_id": image_id, "label": "cross_silver", "agreed": agreed,
                         "disputed": disputed, "segments": [s.model_dump() for s in segments]})  # fmt: skip
            print(f"{image_id}: 일치 {agreed}, 불일치 구간 {disputed}")
            if image_id in reference:
                gold = reference[image_id]
                gaps = silver_gaps(segments, gold["names"], truncated=gold["edge_truncated"])
                print(
                    f"  AI 판독 정답 대비 누락 {gaps.missed} (잘림 {len(gaps.missed_truncated)}), 다른 성분 {gaps.wrong}"
                )
        if rows:
            path = EVAL_DIR / split / "ocr_gold.jsonl"
            text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
            path.write_text(text, encoding="utf-8", newline="\n")


def compare(ids: list[str]) -> None:
    """초안 모델마다 확정 답과 대조한 점수, Sonnet 초안과의 불일치 질문 수, 비용."""
    trials = read_jsonl(trials_path("dev"))
    records = read_drafts() + [t.model_copy(update={"model": t.vendor}) for t in trials]
    by_model: dict[str, dict[str, Draft]] = {}
    for d in records:
        by_model.setdefault(d.model, {})[d.image_id] = d
    sonnet = by_model[config.OCR_GOLD_ANTHROPIC_MODEL]
    golds = {i: gold_for(i) for i in ids}
    for model, drafts in by_model.items():
        total = Counter()
        for image_id in ids:
            if image_id not in drafts:
                continue
            names = ingredient_names(drafts[image_id].text)
            score = score_names(names, golds[image_id][0], truncated=golds[image_id][1])
            questions = sum(
                bool(s.options) for s in align(names, ingredient_names(sonnet[image_id].text))
            )
            total.update(tp=score.tp, fp=score.fp, fn=score.fn, hit=score.truncated_hit,
                         cut=score.truncated_total, questions=questions, images=1, cost=drafts[image_id].cost_usd)  # fmt: skip
            print(
                f"  {model} {image_id}: 맞음 {score.tp}, 틀림·추가 {score.fp}, 빠짐 {score.fn}, F1 {score.f1:.3f}"
            )
        f1 = 2 * total["tp"] / (2 * total["tp"] + total["fp"] + total["fn"])
        print(
            f"{model}: {total['images']}장 F1 {f1:.3f}, 잘린 성분 재현 {total['hit']}/{total['cut']}, "
            f"Sonnet과 다른 질문 {total['questions']}, ${total['cost']:.4f}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="OCR 정답")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pick")
    drafting = sub.add_parser("draft")
    drafting.add_argument("--ids", nargs="+", required=True)
    drafting.add_argument("--max-cost", type=float, required=True)
    drafting.add_argument("--confirm-large-model", action="store_true")
    for name in ("review", "gold", "compare", "silver"):
        sub.add_parser(name).add_argument("--ids", nargs="+", required=True)
    trying = sub.add_parser("trial")
    trying.add_argument("--ids", nargs="+", required=True)
    trying.add_argument("--model", required=True)
    trying.add_argument("--max-cost", type=float, required=True)
    trying.add_argument("--confirm-large-model", action="store_true")
    trying.add_argument("--max-edge", type=int)
    trying.add_argument("--prompt", default=PROMPT_NAME)
    trying.add_argument("--label", default="")
    sub.add_parser("record").add_argument("--answers", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "pick":
        pick()
    elif args.command == "draft":
        draft(args.ids, args.max_cost, args.confirm_large_model)
    elif args.command == "review":
        review(args.ids)
    elif args.command == "trial":
        trial(
            args.ids,
            args.model,
            args.max_cost,
            args.confirm_large_model,
            args.max_edge,
            args.prompt,
            args.label,
        )
    elif args.command == "gold":
        gold(args.ids)
    elif args.command == "compare":
        compare(args.ids)
    elif args.command == "silver":
        silver(args.ids)
    else:
        record(args.answers)


if __name__ == "__main__":
    main()
