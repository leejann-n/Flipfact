"""유료 경로(`--real`)를 가짜 LLM으로 끝까지 돌린다: 실행 기록, 비용, 중단 처리."""

import argparse
import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

from fakes_agent import make_deps, make_retriever
from flipfact import config
from flipfact.eval.router_estimate import EstimatorLLM
from flipfact.eval.router_log import read_rows
from flipfact.observability.cost import BudgetExceededError
from flipfact.router.respond import Assistant
from flipfact.service.analysis import AnalysisService

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("eval_router", ROOT / "scripts/eval_router.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    service = AnalysisService(make_deps(make_retriever(tmp_path), None))
    assistant = Assistant(service, [], snapshot="20261229", today=lambda: date(2026, 12, 29))
    monkeypatch.setattr(module, "_assistant", lambda: assistant)
    monkeypatch.setattr(module, "_real_llm", lambda: EstimatorLLM({}, output_tokens=300))
    monkeypatch.setattr(module, "_git", lambda *a: "" if a[0] == "status" else "abc1234")
    monkeypatch.setattr(module, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(config, "ROUTER_RUNS_PATH", tmp_path / "runs.csv")
    monkeypatch.setattr(config, "LLM_CALL_LOG_PATH", tmp_path / "calls.jsonl")
    monkeypatch.setattr(config, "ROUTER_TEST_SUMMARY_PATH", tmp_path / "summary.json")
    return module


def args(**kwargs) -> argparse.Namespace:  # type: ignore[no-untyped-def]
    base = {"arm": "single", "split": "dev", "check": False, "round": 0, "note": "처음 작성"}
    return argparse.Namespace(**{**base, "confirm_test": False, **kwargs})


def test_a_tuning_run_logs_its_round_score_and_cost(script, capsys) -> None:  # type: ignore[no-untyped-def]
    script.run(args())
    (row,) = read_rows(config.ROUTER_RUNS_PATH)
    assert (row.kind, row.arm, row.round, row.total) == ("tune", "single", 0, 90)
    assert row.cost_usd > 0 and row.commit == "abc1234"
    assert row.followup_total == 22 and row.latency_p95 is not None
    assert row.cost_per_request and row.cost_per_request < row.cost_usd
    out = capsys.readouterr().out
    assert "[single]" in out and "후속 오답" not in out


def test_connection_check_sends_only_two_sentences_per_llm_arm(script) -> None:  # type: ignore[no-untyped-def]
    script.run(args(arm="all", check=True, round=None, note=None))
    (row,) = read_rows(config.ROUTER_RUNS_PATH)
    assert (row.kind, row.round, row.total) == ("check", None, 4)


def test_a_stopped_run_keeps_the_cost_and_does_not_use_a_round(script, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(config, "ROUTER_DEV_MAX_USD", 0.004)  # 몇 번 부른 뒤 상한
    with pytest.raises(BudgetExceededError):
        script.run(args())
    (row,) = read_rows(config.ROUTER_RUNS_PATH)
    assert row.kind == "check" and row.round is None and row.cost_usd > 0


def test_test_split_prints_no_sentences(script, capsys) -> None:  # type: ignore[no-untyped-def]
    script.run(args(arm="all", split="test", round=None, note=None, confirm_test=True))
    assert "오답" not in capsys.readouterr().out
    assert read_rows(config.ROUTER_RUNS_PATH)[0].correct is None
    saved = json.loads(config.ROUTER_TEST_SUMMARY_PATH.read_text(encoding="utf-8"))
    assert set(saved["arms"]) == {"rules", "supervisor", "single"}
    assert len(saved["arms"]["single"]["accuracy_by_repeat"]) == config.ROUTER_TEST_REPEATS
    assert saved["arms"]["rules"]["guard_labeled"] == 10 and saved["commit"] == "abc1234"
