"""측정 스크립트를 가짜 부품으로 돌린다: dry-run, 상한 필수, 요약 저장."""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path

import pytest

from fakes_agent import make_deps, make_retriever

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location(
        "measure_latency", ROOT / "scripts/measure_latency.py"
    )
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    deps = make_deps(make_retriever(tmp_path), None)
    monkeypatch.setattr(module, "_base_deps", lambda: deps)
    monkeypatch.setattr(module, "_git", lambda *a: "" if a[0] == "status" else "abc1234")
    monkeypatch.setattr(module, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(module, "SUMMARY_DIR", tmp_path)
    return module


def args(**kwargs) -> argparse.Namespace:  # type: ignore[no-untyped-def]
    base = {"mode": "deterministic", "repeats": 1, "limit": None, "run": True}
    return argparse.Namespace(**{**base, "max_cost_usd": None, "trace": False, **kwargs})


def test_dry_run_writes_nothing(script, tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    assert script.run(args(mode="full", run=False)) is None

    assert "[dry-run]" in capsys.readouterr().out
    assert not (tmp_path / "results").exists()


def test_a_paid_run_needs_a_cap(script) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit, match="max-cost-usd"):
        script.run(args(mode="full"))


def test_a_run_saves_the_rows_and_a_summary_without_input_text(script, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    result = script.run(args(limit=2))

    saved = json.loads((tmp_path / "latency_deterministic.json").read_text(encoding="utf-8"))
    (rows,) = (tmp_path / "results").glob("*.jsonl")
    assert saved["commit"] == "abc1234" and saved["cases"] == 2
    assert len(rows.read_text(encoding="utf-8").splitlines()) == len(result.entries) == 2
    assert "정제수" not in json.dumps(saved, ensure_ascii=False) + rows.read_text(encoding="utf-8")


def test_uncommitted_code_is_refused(script, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(script, "_git", lambda *a: " M src/x.py")

    with pytest.raises(SystemExit, match="커밋"):
        script.run(args())
