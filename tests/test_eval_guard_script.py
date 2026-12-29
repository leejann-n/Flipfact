"""의료 가드 채점 스크립트: dev는 틀린 문장을 보여주고, test는 건수만 내며 한 번만 돈다."""

import importlib.util
import json
from pathlib import Path

import pytest

from flipfact import config

spec = importlib.util.spec_from_file_location("eval_guard", "scripts/eval_guard.py")
eval_guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_guard)

ROWS = [
    {"text": "임신 중인데 써도 돼", "medical": True, "topics": ["임신·수유"]},
    {"text": "가상의 놓치는 문장", "medical": True, "topics": ["질환"]},
    {"text": "가상의 병원 근처에서 샀어", "medical": False, "topics": []},
    {"text": "향이 좋아", "medical": False, "topics": []},
]


@pytest.fixture
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cases = tmp_path / "guard.jsonl"
    cases.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in ROWS), encoding="utf-8"
    )
    monkeypatch.setattr(config, "ROUTER_GUARD_DEV_PATH", cases)
    monkeypatch.setattr(config, "ROUTER_GUARD_TEST_PATH", cases)
    monkeypatch.setattr(config, "GUARD_TEST_RUNS_PATH", tmp_path / "runs.csv")
    return tmp_path


def test_dev_prints_counts_and_wrong_sentences(paths, capsys) -> None:
    assert eval_guard.main(["--split", "dev"]) == 0
    out = capsys.readouterr().out
    assert "미탐 1/2" in out and "오탐 1/2" in out
    assert "가상의 놓치는 문장" in out and "가상의 병원" in out
    assert not config.GUARD_TEST_RUNS_PATH.exists()


def test_test_split_prints_counts_only_and_runs_once(paths, capsys) -> None:
    assert eval_guard.main(["--split", "test"]) != 0  # --confirm-test 없이는 돌지 않는다
    assert eval_guard.main(["--split", "test", "--confirm-test"]) == 0
    out = capsys.readouterr().out
    assert "미탐 1/2" in out and "가상의" not in out
    assert eval_guard.main(["--split", "test", "--confirm-test"]) != 0
    assert len(config.GUARD_TEST_RUNS_PATH.read_text(encoding="utf-8").splitlines()) == 2
