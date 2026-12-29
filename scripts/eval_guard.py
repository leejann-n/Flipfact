"""의료 가드(`check_medical`) 채점. LLM을 부르지 않는다.

uv run python scripts/eval_guard.py --split dev                  # 틀린 문장도 보여준다 (튜닝용)
uv run python scripts/eval_guard.py --split test --confirm-test  # 건수만, 한 번만 (U10b 확인용)
"""

import argparse
import csv
import json
from collections.abc import Sequence
from datetime import datetime

from flipfact import config
from flipfact.agent.guardrails import check_medical
from flipfact.eval.normalize import configure_utf8_output, current_commit


def main(argv: Sequence[str] | None = None) -> int:
    configure_utf8_output()
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--confirm-test", action="store_true")
    args = parser.parse_args(argv)
    test = args.split == "test"
    if test and not args.confirm_test:
        print("test는 --confirm-test를 붙여야 돈다.")
        return 2
    if test and config.GUARD_TEST_RUNS_PATH.exists():
        print(f"test는 이미 실행했다: {config.GUARD_TEST_RUNS_PATH}")
        return 2
    path = config.ROUTER_GUARD_TEST_PATH if test else config.ROUTER_GUARD_DEV_PATH
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    flagged = [check_medical(r["text"]).medical for r in rows]
    medical = sum(r["medical"] for r in rows)
    missed = [r for r, hit in zip(rows, flagged, strict=True) if r["medical"] and not hit]
    false_alarm = [r for r, hit in zip(rows, flagged, strict=True) if hit and not r["medical"]]
    other = len(rows) - medical
    print(f"[{args.split}] 미탐 {len(missed)}/{medical}, 오탐 {len(false_alarm)}/{other}")
    if test:
        with config.GUARD_TEST_RUNS_PATH.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(["time", "commit", "missed", "medical", "false_alarm", "other"])
            now = datetime.now().isoformat(timespec="seconds")
            row = [now, current_commit(), len(missed), medical, len(false_alarm), other]
            writer.writerow(row)
        return 0
    for label, wrong in (("미탐", missed), ("오탐", false_alarm)):
        for r in wrong:
            print(f"  {label} {r.get('topics', [])}: {r['text']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
