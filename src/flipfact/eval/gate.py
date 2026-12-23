# ruff: noqa: E501  (한국어 설명 줄 길이)
"""회귀 게이트 (ADR-024): LLM이 필요 없는 suite의 test 집계가 기준선보다 떨어지면 실패한다.

    uv run python -m flipfact.eval.gate                      # 비교 (push 전 훅, /wrap)
    uv run python -m flipfact.eval.gate --update-baseline    # 기준선 기록 (작업 트리가 깨끗해야 한다)

- 출력은 집계와 통과/실패뿐이다. 문항별 정오는 만들지 않는다.
- 로컬 데이터가 없는 suite는 "데이터 없음으로 건너뜀"이라고 적는다(조용히 통과시키지 않는다).
- 실행은 test "한 번 실행" 기록과 따로 `gate_run` 로그에 남긴다.
- 기준선을 바꾸는 것은 명시적으로 `--update-baseline`을 붙일 때뿐이다.
"""

import argparse
import csv
import json
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path

from flipfact import config
from flipfact.eval import suites
from flipfact.eval.normalize import (
    configure_utf8_output,
    current_commit,
    require_clean_worktree,
    worktree_is_clean,
)

GATE_RUNNERS: dict[str, suites.Runner] = {
    "normalize": suites.normalize,
    "rules": suites.rules,
    "retrieval": suites.retrieval,
    "report_fixture": suites.report_fixture,
    "allergy": suites.allergy,
}
EPSILON = 1e-9


def compare(
    baseline: Mapping[str, float], current: Mapping[str, float | None], max_drop: float
) -> list[str]:
    failures = []
    for name, base in baseline.items():
        value = current.get(name)
        if value is None:
            failures.append(f"{name}: 값이 없다(기준 {base:.4f})")
        elif base - value > max_drop + EPSILON:
            failures.append(f"{name}: {base:.4f} → {value:.4f} (허용 하락 {max_drop:.4f})")
    return failures


def load_baseline(path: Path) -> dict:
    if not path.exists():
        return {"recorded": {}, "suites": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def _log(path: Path, rows: Sequence[Sequence[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        if new:
            writer.writerow(["time", "commit", "dirty", "kind", "suite", "status", "metrics"])
        writer.writerows(rows)


def run_gate(baseline_path: Path, log_path: Path, *, names: Sequence[str]) -> int:
    baseline = load_baseline(baseline_path)
    context = suites.Context()
    time, commit, dirty = (
        datetime.now().isoformat(timespec="seconds"),
        current_commit(),
        str(not worktree_is_clean()),
    )
    rows: list[list[str]] = []
    failed = False
    for name in names:
        if missing := suites.missing_data(name):
            print(f"[SKIP] 데이터 없음으로 건너뜀({name}: {missing})")
            rows.append([time, commit, dirty, "gate_run", name, "skip", "{}"])
            continue
        expected = baseline["suites"].get(name, {}).get("metrics")
        if not expected:
            print(f"[FAIL] {name}: 기준선이 없다 (실패). --update-baseline으로 기록한다.")
            failed = True
            rows.append([time, commit, dirty, "gate_run", name, "no_baseline", "{}"])
            continue
        result = GATE_RUNNERS[name](context, "test")
        failures = compare(expected, result.metrics, config.GATE_MAX_DROP.get(name, 0.0))
        status = "fail" if failures else "pass"
        failed |= bool(failures)
        shown = ", ".join(
            f"{k} {result.metrics[k]:.4f}({result.counts.get(k, '')})"
            for k in expected
            if result.metrics.get(k) is not None
        )
        print(f"[{status.upper()}] {name} ({result.split or 'dev+test'}) {shown}")
        for line in failures:
            print(f"       실패: {line}")
        rows.append(
            [
                time,
                commit,
                dirty,
                "gate_run",
                name,
                status,
                json.dumps(result.metrics, ensure_ascii=False, sort_keys=True),
            ]
        )
    _log(log_path, rows)
    print("게이트 결과: " + ("실패" if failed else "통과"))
    return int(failed)


def update_baseline(path: Path, log_path: Path, *, names: Sequence[str], commit: str) -> None:
    baseline = load_baseline(path)
    context = suites.Context()
    for name in names:
        if missing := suites.missing_data(name):
            raise SystemExit(f"{name}: {missing}. 기준선을 기록할 수 없다.")
        result = GATE_RUNNERS[name](context, "test")
        old = baseline["suites"].get(name, {}).get("metrics", {})
        for key, value in result.metrics.items():
            print(f"{name}.{key}: {old.get(key, '(없음)')} → {value}  {result.counts.get(key, '')}")
        baseline["suites"][name] = {
            "metrics": {k: v for k, v in result.metrics.items() if v is not None},
            "counts": result.counts,
        }
        baseline["recorded"][name] = {
            "commit": commit,
            "time": datetime.now().isoformat(timespec="seconds"),
            "split": result.split or "dev+test",
        }
        metrics = json.dumps(result.metrics, ensure_ascii=False, sort_keys=True)
        now = datetime.now().isoformat(timespec="seconds")
        _log(log_path, [[now, commit, "False", "gate_baseline", name, "recorded", metrics]])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="회귀 게이트")
    parser.add_argument(
        "--suite", action="append", choices=sorted(GATE_RUNNERS), help="생략하면 전부"
    )
    parser.add_argument("--update-baseline", action="store_true")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    configure_utf8_output()
    names = args.suite or list(GATE_RUNNERS)
    if args.update_baseline:
        require_clean_worktree()
        update_baseline(
            config.BASELINE_PATH, config.GATE_RUNS_PATH, names=names, commit=current_commit()
        )
        return
    raise SystemExit(run_gate(config.BASELINE_PATH, config.GATE_RUNS_PATH, names=names))


if __name__ == "__main__":
    main()
