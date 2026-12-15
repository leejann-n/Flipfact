# ruff: noqa: E501
"""test 라벨 사람 확인 (대화용). 사용법:
init                     확인 큐를 만든다 (한 번만)
show N [M]               N번(부터 M번까지) 묶음을 보여준다
answer N "o" | "x 정답"  사람의 답을 기록한다 (사람이 한 답만 넣는다)
status                   진행 상황
apply                    기록된 답을 라벨 파일에 반영한다 (checked=human)
"""

import csv
import sys
from pathlib import Path

from flipfact.config import NORMALIZE_EVAL_DIR
from flipfact.eval.normalize_candidates import MasterIndex
from flipfact.eval.normalize_gold import count_by_check_group, read_labels, write_labels
from flipfact.eval.normalize_review import (
    apply_answers,
    apply_rule_checks,
    build_queue,
    format_item,
    format_table,
    load_queue,
    read_answers,
    read_memos,
    record_answer,
    save_queue,
)
from flipfact.eval.normalize_rules import NameKeyTable

LOCAL = Path(NORMALIZE_EVAL_DIR) / "local"
QUEUE = LOCAL / "test_review_queue.json"
ANSWERS = LOCAL / "test_review_answers.csv"
LABELS = Path(NORMALIZE_EVAL_DIR) / "normalize_labels.csv"


def main(argv: list[str]) -> None:
    command = argv[0]
    if command == "init":
        with (LOCAL / "normalize_review_test.csv").open(encoding="utf-8-sig", newline="") as f:
            sheet = list(csv.DictReader(f))
        ids = {
            (lab.product_id, lab.token_index): lab.ingredient_ids
            for lab in read_labels(LABELS)
            if lab.split == "test"
        }
        queue = build_queue(sheet, ids, MasterIndex())
        save_queue(QUEUE, queue)
        from collections import Counter

        print(len(queue), "묶음", dict(Counter(q["stage"] for q in queue)))
    elif command == "show":
        queue = load_queue(QUEUE)
        start = int(argv[1])
        end = int(argv[2]) if len(argv) > 2 else start
        answers = read_answers(ANSWERS)
        for item in queue[start - 1 : end]:
            print(format_item(item) + ("   (이미 답함)" if item["no"] in answers else ""))
            print()
    elif command == "answer":
        record_answer(
            ANSWERS, int(argv[1]), argv[2], len(load_queue(QUEUE)), argv[3] if len(argv) > 3 else ""
        )
        print("기록:", argv[1], argv[2])
    elif command == "table":
        queue = load_queue(QUEUE)
        print(format_table([q for q in queue if int(argv[1]) <= q["no"] <= int(argv[2])]))
    elif command == "status":
        queue, answers = load_queue(QUEUE), read_answers(ANSWERS)
        for stage in ("C", "A_diff", "B", "A_random"):
            nos = [q["no"] for q in queue if q["stage"] == stage]
            print(stage, f"{sum(n in answers for n in nos)}/{len(nos)}")
    elif command == "apply":
        labels = read_labels(LABELS)
        queue, answers = load_queue(QUEUE), read_answers(ANSWERS)
        updated = apply_answers(labels, queue, answers, memos=read_memos(ANSWERS))
        updated = apply_rule_checks(updated, queue, answers, NameKeyTable(MasterIndex()))
        write_labels(LABELS, updated)
        for split in ("dev", "test"):
            print(split, count_by_check_group(updated, split))


if __name__ == "__main__":
    main(sys.argv[1:])
