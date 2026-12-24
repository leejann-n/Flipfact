"""로컬 훅의 ruff 검사가 CI와 같은 명령·범위인지 확인한다.

훅이 커밋한 Python 파일만 보던 때에, 마크다운 코드 블록 때문에 CI만 실패하고
테스트 단계가 건너뛰어진 일이 있었다(`c61aaff`). 린트(`ruff check`)도 같은 이유로 맞춘다.
"""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
# 훅 id → CI 단계에서 그 명령을 찾는 글자
RUFF_HOOKS = {"ruff-check": "ruff check", "ruff-format": "ruff format"}


def _hook(hook_id: str) -> dict:
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hooks = [hook for repo in config["repos"] for hook in repo["hooks"]]
    return next(hook for hook in hooks if hook["id"] == hook_id)


def _ci_command(marker: str) -> str:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["test"]["steps"]
    return next(step["run"] for step in steps if marker in step.get("run", ""))


@pytest.mark.parametrize(("hook_id", "marker"), RUFF_HOOKS.items())
def test_ruff_hook_runs_the_same_command_as_ci(hook_id: str, marker: str) -> None:
    assert _hook(hook_id)["entry"] == _ci_command(marker)


@pytest.mark.parametrize("hook_id", RUFF_HOOKS)
def test_ruff_hook_checks_the_whole_repository_whatever_changed(hook_id: str) -> None:
    hook = _hook(hook_id)
    assert hook["pass_filenames"] is False
    assert hook["always_run"] is True
    assert "types_or" not in hook


@pytest.mark.parametrize("hook_id", RUFF_HOOKS)
def test_ruff_hook_also_runs_before_push(hook_id: str) -> None:
    # 병합 커밋은 pre-commit 단계를 거치지 않는다.
    assert set(_hook(hook_id)["stages"]) == {"pre-commit", "pre-push"}
