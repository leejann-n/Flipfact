"""회수 이력 품목명 매칭 평가 (ADR-049). LLM·네트워크를 쓰지 않는다.

사용:
  uv run python scripts/eval_recall.py build              # 평가 사례를 만들고 해시를 기록
  uv run python scripts/eval_recall.py dev                # 임계값별 dev 결과와 선택
  uv run python scripts/eval_recall.py test --confirm-test  # 보고용. 한 번만 실행한다
"""

import argparse
import csv
import hashlib
import re
import subprocess
import sys
from datetime import datetime

from flipfact import config
from flipfact.eval.metrics import wilson_interval
from flipfact.eval.recall_cases import (
    RecallCase,
    RecallScore,
    build_cases,
    score_cases,
    select_threshold,
)
from flipfact.ingest.recalls import read_recalls

_PRODUCT_NAME = re.compile(r"^### .*제품명: ([^|]+?)\s*\|")


def _product_names() -> list[str]:
    names = []
    for path in sorted(config.PRODUCTS_RAW_DIR.glob("*.txt")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if match := _PRODUCT_NAME.match(line):
                names.append(match.group(1))
    return names


def _load(split: str) -> list[RecallCase]:
    data = config.RECALL_CASES_PATH.read_bytes()
    recorded = config.RECALL_CASES_HASH_PATH.read_text(encoding="utf-8").split()[0]
    if hashlib.sha256(data).hexdigest() != recorded:
        raise SystemExit("평가 사례가 기록한 해시와 다르다")
    cases = [RecallCase.model_validate_json(line) for line in data.decode("utf-8").splitlines()]
    return [c for c in cases if c.split == split]


def _line(name: str, count: int, total: int) -> str:
    low, high = wilson_interval(count, total)
    return f"{name} {count}/{total} = {count / total:.1%} (Wilson {low:.1%}~{high:.1%})"


def _report(cases: list[RecallCase], score: RecallScore) -> None:
    print(_line("미탐", score.misses, score.positives))
    print(_line("오탐", score.false_alarms, score.negatives))
    print(f"양성의 서로 다른 실제 이름 {len({c.expected for c in cases if c.expected})}개")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "dev", "test"))
    parser.add_argument("--confirm-test", action="store_true")
    args = parser.parse_args()
    records, snapshot = read_recalls(config.RECALL_DB_PATH)

    if args.command == "build":
        cases = build_cases(records, _product_names(), seed=config.RECALL_EVAL_SEED)
        text = "".join(c.model_dump_json() + "\n" for c in cases)
        config.RECALL_CASES_PATH.parent.mkdir(parents=True, exist_ok=True)
        config.RECALL_CASES_PATH.write_text(text, encoding="utf-8", newline="\n")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        config.RECALL_CASES_HASH_PATH.write_text(
            f"{digest}  recall_cases.jsonl (snapshot {snapshot})\n", encoding="utf-8", newline="\n"
        )
        for split in ("dev", "test"):
            chosen = [c for c in cases if c.split == split]
            positive = sum(bool(c.expected) for c in chosen)
            print(f"{split}: 양성 {positive}, 음성 {len(chosen) - positive}")
        return 0

    if args.command == "dev":
        cases = _load("dev")
        scores = {t: score_cases(cases, records, threshold=t) for t in config.RECALL_THRESHOLD_GRID}
        for t, s in scores.items():
            print(f"{t:5.0f}  미탐 {s.misses}/{s.positives}  오탐 {s.false_alarms}/{s.negatives}")
        chosen = select_threshold(scores)
        print(f"선택: {chosen}")
        _report(cases, scores[chosen])
        return 0

    if not args.confirm_test:
        raise SystemExit("test는 --confirm-test가 필요하다")
    if config.RECALL_TEST_RUNS_PATH.exists():
        raise SystemExit("test 실행 기록이 이미 있다")
    if subprocess.run(["git", "status", "--porcelain"], capture_output=True, check=True).stdout:
        raise SystemExit("커밋하지 않은 변경이 있다")
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    cases = _load("test")
    score = score_cases(cases, records, threshold=config.RECALL_MATCH_THRESHOLD)
    with config.RECALL_TEST_RUNS_PATH.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(
            ["time", "commit", "snapshot", "threshold", "positives", "misses", "negatives"]
            + ["false_alarms"]
        )
        writer.writerow(
            [datetime.now().isoformat(timespec="seconds"), commit, snapshot]
            + [config.RECALL_MATCH_THRESHOLD, score.positives, score.misses]
            + [score.negatives, score.false_alarms]
        )
    _report(cases, score)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(main())
