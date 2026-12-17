# ruff: noqa: E501  (한국어 설명 줄 길이)
"""통합 평가 러너.

    uv run python -m flipfact.eval.run --suite all                      # dev (기본)
    uv run python -m flipfact.eval.run --suite all --split test --confirm-test --allow-rerun
    uv run python -m flipfact.eval.run --suite report --split dev --llm fake   # report_run에 넘긴다

- 결과는 `data/eval/results/<suite>/<split>/<시각>.json`(gitignore)에 저장하고 요약 표를 낸다. 표에는 split을 적는다.
- `all`은 LLM을 쓰지 않는 suite만 돌린다. report는 비용이 들어 따로 부른다.
- test는 `--confirm-test`가 있어야 하고, suite마다 "한 번 실행" 기록을 확인한다(다시 보려면 `--allow-rerun`).
  test에서도 집계만 낸다.
"""

import argparse
import json
import sys
from datetime import datetime

from flipfact import config
from flipfact.eval import report_run, suites
from flipfact.eval.normalize import (
    configure_utf8_output,
    current_commit,
    frozen_config,
    guard_test_run,
    record_test_run,
    require_clean_worktree,
)

RUNNERS: dict[str, suites.Runner] = {
    "normalize": suites.normalize,
    "regulation_parse": suites.regulation_parse,
    "rules": suites.rules,
    "retrieval": suites.retrieval,
    "ocr": suites.ocr,
}
NOT_IMPLEMENTED = {"routine": "Phase 08", "router": "Phase 09"}
RESULTS_DIR = config.EVAL_RESULTS_DIR


def _test_runs_path(name: str) -> str | None:
    return {
        "normalize": str(config.NORMALIZE_TEST_RUNS_PATH),
        "rules": str(config.RULES_TEST_RUNS_PATH),
        "retrieval": str(config.RETRIEVAL_TEST_RUNS_PATH),
        "ocr": str(config.OCR_TEST_RUNS_PATH),
    }.get(name)


def _record_test(name: str) -> None:
    from pathlib import Path

    from flipfact.eval import retrieval_run, rules_run

    path = _test_runs_path(name)
    if path is None:
        return
    if name == "normalize":
        record_test_run(Path(path), "real", suites.NORMALIZE_STAGES)
    elif name == "ocr":
        record_test_run(Path(path), "ocr", suites.NORMALIZE_STAGES)
    else:
        {"rules": rules_run.record_test_run, "retrieval": retrieval_run.record_test_run}[name](
            Path(path)
        )


def _guard(names: list[str], confirm: bool, allow_rerun: bool) -> None:
    """계산을 시작하기 전에 모든 suite의 test 규칙을 확인한다."""
    from pathlib import Path

    if not confirm:
        raise SystemExit("test는 최종 보고용이다. 정말 돌릴 때만 --confirm-test를 붙인다.")
    for name in names:
        if path := _test_runs_path(name):
            guard_test_run(
                Path(path), confirm, allow_rerun, "real" if name == "normalize" else name
            )
    require_clean_worktree()


def format_table(results: list[suites.SuiteResult]) -> str:
    lines = ["| suite | split | 지표 | 값 | 근거 |", "|---|---|---|---|---|"]
    for result in results:
        for key, value in result.metrics.items():
            shown = "-" if value is None else f"{value:.4f}"
            lines.append(
                f"| {result.suite} | {result.split or '분할 없음'} | {key} | {shown} | {result.counts.get(key, '')} |"
            )
    return "\n".join(lines)


def _save(result: suites.SuiteResult, split: str, stamp: str) -> None:
    path = RESULTS_DIR / result.suite / split / f"{stamp}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {**result.model_dump(), "commit": current_commit(), "config": frozen_config()}
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="통합 평가 러너")
    parser.add_argument(
        "--suite", required=True, choices=[*RUNNERS, "report", *NOT_IMPLEMENTED, "all"]
    )
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--confirm-test", action="store_true")
    parser.add_argument("--allow-rerun", action="store_true")
    args, rest = parser.parse_known_args(sys.argv[1:] if argv is None else argv)
    configure_utf8_output()
    if args.suite == "report":
        passed = ["--split", args.split]
        passed += ["--confirm-test"] if args.confirm_test else []
        passed += ["--allow-rerun"] if args.allow_rerun else []
        report_run.main(passed + rest)
        return
    if rest:
        parser.error(f"알 수 없는 옵션: {' '.join(rest)}")
    if args.suite in NOT_IMPLEMENTED:
        print(f"{args.suite}: 미구현 ({NOT_IMPLEMENTED[args.suite]})")
        return
    names = list(RUNNERS) if args.suite == "all" else [args.suite]
    if args.split == "test":
        _guard(names, args.confirm_test, args.allow_rerun)
    context, stamp = suites.Context(), datetime.now().strftime("%Y%m%d-%H%M%S")
    results = []
    for name in names:
        if missing := suites.missing_data(name):
            print(f"{name}: 데이터 없음으로 건너뜀 ({missing})")
            continue
        result = RUNNERS[name](context, args.split)
        _save(result, args.split, stamp)
        if args.split == "test" and result.metrics:  # 잰 것이 없으면 실행으로 치지 않는다
            _record_test(name)
        results.append(result)
    print(f"\n## 평가 요약 (split={args.split}, commit {current_commit()})\n")
    print(format_table(results))
    if args.suite == "all":
        print("\nreport: LLM을 써서 all에서 뺐다 (--suite report --llm fake|real)")
        for name, phase in NOT_IMPLEMENTED.items():
            print(f"{name}: 미구현 ({phase})")


if __name__ == "__main__":
    main()
