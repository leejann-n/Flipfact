# ruff: noqa: E501  (한국어 설명 줄 길이)
"""judge 신뢰도용 사람 채점 도구 (ADR-023). LLM을 쓰지 않고 judge 판정을 보여주지 않는다.

uv run python scripts/judge_label.py build --records <report test 결과 폴더>
uv run python scripts/judge_label.py next [--stage 2]
uv run python scripts/judge_label.py set <pair_id> yes|no|unsure [--note "..."]
uv run python scripts/judge_label.py status
"""

import argparse
import sys
from pathlib import Path

from flipfact import config
from flipfact.eval.judge import JudgePair, natural_pairs
from flipfact.eval.judge_sample import (
    build_queue,
    next_item,
    quotas,
    read_labels,
    record_label,
    valid_counts,
)
from flipfact.eval.report_run import load_records


def load_queue() -> list[JudgePair]:
    return [
        JudgePair.model_validate_json(x)
        for x in config.JUDGE_SAMPLE_PATH.read_text(encoding="utf-8").splitlines()
    ]


def build(records_dir: Path) -> None:
    if read_labels(config.JUDGE_LABELS_PATH):
        raise SystemExit("이미 채점한 라벨이 있다. 표본을 다시 만들지 않는다.")
    queue = build_queue(natural_pairs(load_records(records_dir)))
    config.JUDGE_SAMPLE_PATH.write_text(
        "".join(p.model_dump_json() + "\n" for p in queue), encoding="utf-8", newline="\n"
    )
    counts: dict[str, int] = {}
    for pair in queue:
        counts[pair.stratum] = counts.get(pair.stratum, 0) + 1
    print(
        f"대기열 {len(queue)}문장 저장. 층별 {counts}, 1단계 필요 {quotas(1)}, 2단계 누적 {quotas(2)}"
    )


def show_next(stage: int) -> None:
    queue, labels = load_queue(), read_labels(config.JUDGE_LABELS_PATH)
    pair = next_item(queue, labels, stage=stage)
    done = sum(valid_counts(queue, labels).values())
    total = sum(quotas(stage).values())
    if pair is None:
        print(f"{stage}단계에서 더 물을 문장이 없다. 유효 라벨 {done}/{total}.")
        return
    print(f"[{done + 1}/{total}] pair_id {pair.pair_id}")
    print(f"문장: {pair.claim_text}")
    print("인용한 근거:")
    for e in pair.evidence:
        print(f"  [{e.id}] {e.text}")
    print("이 근거가 문장을 뒷받침하는가? 맞음(yes) / 틀림(no) / 판단 불가(unsure)")


def status() -> None:
    queue, labels = load_queue(), read_labels(config.JUDGE_LABELS_PATH)
    print(
        f"유효 라벨(층별): {valid_counts(queue, labels)}, 판단 불가 {sum(x.label == 'unsure' for x in labels)}"
    )
    for stage in (1, 2):
        print(f"{stage}단계 할당: {quotas(stage)}")


def main(argv: list[str]) -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    parser = argparse.ArgumentParser(description="judge 신뢰도 사람 채점")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build").add_argument("--records", type=Path, required=True)
    sub.add_parser("next").add_argument("--stage", type=int, default=1)
    setter = sub.add_parser("set")
    setter.add_argument("pair_id")
    setter.add_argument("label", choices=["yes", "no", "unsure"])
    setter.add_argument("--note", default="")
    setter.add_argument("--replace", action="store_true")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    if args.command == "build":
        build(args.records)
    elif args.command == "next":
        show_next(args.stage)
    elif args.command == "set":
        if args.pair_id not in {p.pair_id for p in load_queue()}:
            raise SystemExit(f"대기열에 없는 pair_id: {args.pair_id}")
        record_label(
            config.JUDGE_LABELS_PATH, args.pair_id, args.label, note=args.note, replace=args.replace
        )
        print("기록했다.")
    else:
        status()


if __name__ == "__main__":
    main(sys.argv[1:])
