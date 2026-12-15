# ruff: noqa: E501
"""규칙 엔진을 (1) 사람이 답한 문항과 비교하고 (2) 아직 답 없는 큐에 시험 적용한다. 라벨 파일은 건드리지 않는다."""

import sys
from collections import Counter
from pathlib import Path

from flipfact.config import NORMALIZE_EVAL_DIR
from flipfact.eval.normalize_candidates import MasterIndex
from flipfact.eval.normalize_review import load_queue, read_answers, resolve_correction
from flipfact.eval.normalize_rules import NameKeyTable, apply_rules

LOCAL = Path(NORMALIZE_EVAL_DIR) / "local"


def expected_of(item: dict, answer: str) -> tuple[str, tuple[str, ...]]:
    if answer == "o":
        return item["kind"], tuple(item["label_ids"])
    return resolve_correction(answer[2:])


def main() -> None:
    queue = load_queue(LOCAL / "test_review_queue.json")
    answers = read_answers(LOCAL / "test_review_answers.csv")
    table = NameKeyTable(MasterIndex())
    upto = int(sys.argv[1]) if len(sys.argv) > 1 else 10

    print(f"== 사람이 답한 1~{upto}번과 규칙 엔진 비교 ==")
    tally = Counter()
    for item in queue:
        if item["no"] > upto or item["no"] not in answers:
            continue
        want = expected_of(item, answers[item["no"]])
        out = apply_rules(item["token"], table)
        if out.status == "abstain":
            verdict = "규칙 없음(사람 몫)"
        elif out.status == "conflict":
            verdict = "충돌(다름)"
        else:
            verdict = "같음" if (out.kind, out.ingredient_ids) == want else "다름"
        tally[verdict] += 1
        rules = ",".join(h.rule for h in out.hits) or "-"
        print(
            f"{item['no']:>3}번 사람={want[0]:<17} 엔진={out.kind or out.status:<17} {verdict}  [{rules}]"
        )
    print(dict(tally))

    print("\n== 답 없는 나머지 큐에 시험 적용 (기록하지 않음) ==")
    stage_tally: Counter = Counter()
    rows_tally: Counter = Counter()
    left = []
    for item in queue:
        if item["no"] in answers:
            continue
        out = apply_rules(item["token"], table)
        label = (item["kind"], tuple(item["label_ids"]))
        if out.status == "decided" and (out.kind, out.ingredient_ids) == label:
            outcome = "규칙 확인(라벨과 같음)"
        elif out.status == "decided":
            outcome = "규칙과 라벨이 다름"
        elif out.status == "conflict":
            outcome = "규칙끼리 충돌"
        else:
            outcome = "규칙 없음"
        stage_tally[(item["stage"], outcome)] += 1
        rows_tally[outcome] += len(item["rows"])
        if outcome != "규칙 확인(라벨과 같음)":
            left.append((item["no"], item["stage"], outcome))
    for key in sorted(stage_tally):
        print(key, stage_tally[key])
    print("묶음 합계:", dict(Counter(o for (_, o), n in stage_tally.items() for _ in range(n))))
    print("행 합계:", dict(rows_tally))
    print("사람이 볼 번호:", [n for n, _, _ in left])
    print("규칙과 라벨이 다르거나 충돌한 것:", [(n, o) for n, _, o in left if o != "규칙 없음"])


if __name__ == "__main__":
    main()
