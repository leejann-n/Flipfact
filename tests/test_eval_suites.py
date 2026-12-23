# ruff: noqa: E501  (한국어 설명 줄 길이)
"""통합 러너와 회귀 게이트. 데이터·모델 없이 가짜 suite로 시험한다."""

import json
from pathlib import Path

import pytest

from flipfact.eval import gate, run, suites
from flipfact.eval.suites import SuiteResult


def result(name: str, split: str | None = "test", **metrics: float | None) -> SuiteResult:
    return SuiteResult(suite=name, split=split, metrics=metrics)


def test_compare_fails_only_when_a_metric_drops_more_than_allowed() -> None:
    baseline = {"a": 0.90, "b": 0.90}

    assert gate.compare(baseline, {"a": 0.89, "b": 0.95}, 0.01) == []
    failures = gate.compare(baseline, {"a": 0.8899, "b": 0.90}, 0.01)
    assert len(failures) == 1 and failures[0].startswith("a:")


def test_zero_tolerance_fails_on_any_drop() -> None:
    assert gate.compare({"a": 0.889}, {"a": 0.889}, 0.0) == []
    assert gate.compare({"a": 0.889}, {"a": 0.888}, 0.0)


def test_a_metric_that_disappeared_is_a_failure_not_a_pass() -> None:
    assert gate.compare({"a": 0.5}, {}, 0.1)
    assert gate.compare({"a": 0.5}, {"a": None}, 0.1)


def write_baseline(path: Path, **suite_metrics: dict[str, float]) -> None:
    data = {"recorded": {}, "suites": {k: {"metrics": v} for k, v in suite_metrics.items()}}
    path.write_text(json.dumps(data), encoding="utf-8")


def fake_runners(
    monkeypatch: pytest.MonkeyPatch, *, rules: float = 0.9, missing: str | None = None
) -> None:
    runners = {
        "rules": lambda ctx, split: result("rules", strict_recall=rules),
        "normalize": lambda ctx, split: result("normalize", accuracy=0.99),
    }
    monkeypatch.setattr(gate, "GATE_RUNNERS", runners)
    monkeypatch.setattr(suites, "missing_data", lambda name: "DB 없음" if name == missing else None)


def test_gate_exits_nonzero_on_a_drop_and_logs_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_baseline(tmp_path / "b.json", rules={"strict_recall": 0.9}, normalize={"accuracy": 0.99})
    fake_runners(monkeypatch, rules=0.8)
    log = tmp_path / "runs.csv"

    code = gate.run_gate(tmp_path / "b.json", log, names=["rules", "normalize"])

    out = capsys.readouterr().out
    assert code == 1 and "실패" in out and "strict_recall" in out
    assert "rules" in log.read_text(encoding="utf-8") and "fail" in log.read_text(encoding="utf-8")


def test_gate_states_that_a_suite_was_skipped_for_missing_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_baseline(tmp_path / "b.json", rules={"strict_recall": 0.9}, normalize={"accuracy": 0.99})
    fake_runners(monkeypatch, missing="rules")

    code = gate.run_gate(tmp_path / "b.json", tmp_path / "runs.csv", names=["rules", "normalize"])

    assert code == 0
    assert "데이터 없음으로 건너뜀(rules" in capsys.readouterr().out


def test_gate_fails_when_a_suite_has_no_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_baseline(tmp_path / "b.json", normalize={"accuracy": 0.99})
    fake_runners(monkeypatch)

    assert (
        gate.run_gate(tmp_path / "b.json", tmp_path / "runs.csv", names=["rules", "normalize"]) == 1
    )


def test_update_baseline_records_current_values_and_keeps_other_suites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_baseline(tmp_path / "b.json", retrieval={"mrr": 1.0})
    fake_runners(monkeypatch, rules=0.889)

    gate.update_baseline(
        tmp_path / "b.json", tmp_path / "runs.csv", names=["rules"], commit="abc1234"
    )

    data = json.loads((tmp_path / "b.json").read_text(encoding="utf-8"))
    assert data["suites"]["rules"]["metrics"] == {"strict_recall": 0.889}
    assert data["suites"]["retrieval"]["metrics"] == {"mrr": 1.0}
    assert data["recorded"]["rules"]["commit"] == "abc1234"
    assert "gate_baseline" in (tmp_path / "runs.csv").read_text(encoding="utf-8")


def test_unimplemented_suites_say_which_phase(capsys: pytest.CaptureFixture[str]) -> None:
    run.main(["--suite", "router"])

    assert "미구현 (Phase 09)" in capsys.readouterr().out


def test_routine_is_not_a_suite() -> None:
    """루틴 검사는 지표가 아니라 안내 기능이다 (ADR-045)."""
    assert "routine" not in run.NOT_IMPLEMENTED
    with pytest.raises(SystemExit):
        run.main(["--suite", "routine"])


def test_all_excludes_report_and_writes_one_json_per_suite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    called: list[tuple[str, str]] = []

    def fake(name: str):  # type: ignore[no-untyped-def]
        def runner(ctx: object, split: str) -> SuiteResult:
            called.append((name, split))
            return result(name, split, score=1.0)

        return runner

    monkeypatch.setattr(
        run,
        "RUNNERS",
        {n: fake(n) for n in ("normalize", "regulation_parse", "rules", "retrieval")},
    )
    monkeypatch.setattr(suites, "missing_data", lambda name: None)
    monkeypatch.setattr(run, "RESULTS_DIR", tmp_path)

    run.main(["--suite", "all"])

    assert [n for n, _ in called] == ["normalize", "regulation_parse", "rules", "retrieval"]
    assert {s for _, s in called} == {"dev"}
    assert len(list(tmp_path.glob("*/dev/*.json"))) == 4
    out = capsys.readouterr().out
    assert "split" in out and "dev" in out and "report" in out and "미구현 (Phase 08)" in out


def test_test_split_needs_explicit_confirmation() -> None:
    with pytest.raises(SystemExit, match="confirm-test"):
        run.main(["--suite", "all", "--split", "test"])


def test_report_suite_is_delegated_to_the_report_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr("flipfact.eval.report_run.main", lambda argv: seen.append(argv))

    run.main(["--suite", "report", "--split", "dev", "--llm", "fake"])

    assert seen == [["--split", "dev", "--llm", "fake"]]


def test_unknown_options_are_rejected_for_other_suites() -> None:
    with pytest.raises(SystemExit):
        run.main(["--suite", "rules", "--llm", "fake"])


def test_regulation_parse_reports_the_recorded_review_without_item_rows() -> None:
    r = suites.regulation_parse()

    assert r.split is None
    assert 0.99 <= r.metrics["point_accuracy_before_fix"] <= 1.0  # type: ignore[operator]
    assert r.metrics["sample_wilson_low"] is not None


def test_test_split_runs_every_guard_before_computing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """실제 test를 읽지 않고 test 경로의 순서만 시험한다."""
    events: list[str] = []
    monkeypatch.setattr(run, "guard_test_run", lambda p, c, a, s: events.append(f"guard:{s}"))
    monkeypatch.setattr(run, "require_clean_worktree", lambda: events.append("clean"))
    monkeypatch.setattr(run, "_record_test", lambda n: events.append(f"record:{n}"))
    monkeypatch.setattr(
        run, "RUNNERS", {"rules": lambda ctx, split: result("rules", split, score=1.0)}
    )
    monkeypatch.setattr(suites, "missing_data", lambda name: None)
    monkeypatch.setattr(run, "RESULTS_DIR", tmp_path)

    run.main(["--suite", "all", "--split", "test", "--confirm-test", "--allow-rerun"])

    assert events == ["guard:rules", "clean", "record:rules"]


# ---- 알레르기 suite (ADR-044 결정 11) ----


def test_allergy_is_a_gate_suite_and_needs_the_master_db(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "allergy" in gate.GATE_RUNNERS
    monkeypatch.setattr(suites.config, "DB_PATH", Path("없는/경로.sqlite"))
    assert "DB 없음" in (suites.missing_data("allergy") or "")


def test_allergy_gate_metrics_are_the_found_rate_and_the_no_false_alarm_rate() -> None:
    from flipfact.eval.allergy_cases import AllergyCase, CaseToken

    def case(i: str, present: bool) -> AllergyCase:
        return AllergyCase(
            id=i, split="test", input="x", input_id="a", variant_type="typo",
            variant_source="script", expected_present=present,
            tokens=[CaseToken(text="y", ingredient_id="b")],
        )  # fmt: skip

    cases = [
        case("p1", True),
        case("p2", True),
        case("p3", True),
        case("n1", False),
        case("n2", False),
    ]
    verdicts = {"p1": "found", "p2": "uncertain", "p3": "none", "n1": "found", "n2": "unrecognized"}

    result = suites.allergy_metrics(cases, lambda c: verdicts[c.id])

    assert result.suite == "allergy" and result.split == "test"
    assert result.metrics == {"found_rate": 1 / 3, "no_false_alarm_rate": 1 / 2}
    assert result.counts == {"found_rate": "1/3", "no_false_alarm_rate": "1/2"}
    # 사례별 정오는 담지 않는다(게이트가 test를 반복해 읽어도 단서가 안 나오게, ADR-024)
    assert set(result.model_dump()) == {"suite", "split", "metrics", "counts"}


def test_the_allergy_gate_allows_no_drop() -> None:
    assert gate.config.GATE_MAX_DROP["allergy"] == 0.0
