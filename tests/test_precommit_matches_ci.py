"""로컬 훅의 포맷 검사가 CI와 같은 범위인지 확인한다.

훅이 커밋한 Python 파일만 보던 때에, 마크다운 코드 블록 때문에 CI만 실패하고
테스트 단계가 건너뛰어진 일이 있었다(`c61aaff`).
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _format_hook() -> dict:
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hooks = [hook for repo in config["repos"] for hook in repo["hooks"]]
    return next(hook for hook in hooks if hook["id"] == "ruff-format")


def _ci_format_command() -> str:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["test"]["steps"]
    return next(step["run"] for step in steps if "ruff format" in step.get("run", ""))


def test_format_hook_runs_the_same_command_as_ci() -> None:
    assert _format_hook()["entry"] == _ci_format_command()


def test_format_hook_checks_the_whole_repository_whatever_changed() -> None:
    hook = _format_hook()
    assert hook["pass_filenames"] is False
    assert hook["always_run"] is True
    assert "types_or" not in hook


def test_format_hook_also_runs_before_push() -> None:
    # 병합 커밋은 pre-commit 단계를 거치지 않는다.
    assert set(_format_hook()["stages"]) == {"pre-commit", "pre-push"}
