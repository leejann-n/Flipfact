"""배포용 `app/requirements.txt`를 `uv.lock`에서 만든다.

- 개발·평가 전용 패키지(pytest, ruff, matplotlib, rapidocr, openai 등)는 뺀다(`--no-dev`).
- Linux의 PyTorch는 CPU 전용 휠을 **주소와 해시로 직접** 지정한다. 인덱스 줄을 넣으면 uv가
  "패키지는 첫 인덱스에서만 찾는다"는 규칙으로 PyTorch 인덱스의 옛 `charset-normalizer` 등이
  PyPI 것을 가려 설치가 풀리지 않는다(2026-12-21 확인).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

HEADER = (
    "# 자동 생성 파일이다. 직접 고치지 않는다.\n"
    "# 다시 만들기: uv run python scripts/export_runtime_requirements.py\n"
    "# Streamlit Community Cloud는 진입 파일(app/main.py) 폴더의 이 파일을\n"
    "# 루트의 uv.lock보다 먼저 쓴다.\n"
)
_LINUX_CPU_TORCH = re.compile(r"^torch==[^\s;]+\+cpu ; sys_platform == 'linux'$", re.MULTILINE)
_WHEEL_MARK = "cp312-cp312-manylinux"


def render_requirements(exported: str, lock: dict[str, Any]) -> str:
    """`uv export` 결과의 Linux torch 줄을 CPU 휠 주소로 바꾸고 머리글을 붙인다."""
    url, digest = _cpu_wheel(lock)
    line = (
        f"torch @ {url}#sha256={digest} ; sys_platform == 'linux' and platform_machine == 'x86_64'"
    )
    body, count = _LINUX_CPU_TORCH.subn(line, exported)
    if count != 1:
        raise ValueError("export 결과에서 Linux CPU torch 줄을 하나 찾지 못했다")
    return HEADER + "\n" + body


def _cpu_wheel(lock: dict[str, Any]) -> tuple[str, str]:
    for package in lock["package"]:
        if package["name"] == "torch" and str(package["version"]).endswith("+cpu"):
            for wheel in package.get("wheels", []):
                if _WHEEL_MARK in wheel["url"] and "x86_64" in wheel["url"]:
                    return wheel["url"], wheel["hash"].removeprefix("sha256:")
    raise ValueError("uv.lock에서 torch의 Linux x86_64 CPU 휠(cp312)을 찾지 못했다")


def export_runtime_requirements(lock: dict[str, Any], *, cwd: Path) -> str:
    result = subprocess.run(
        [
            "uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes",
            "--no-header", "--format", "requirements-txt",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        cwd=cwd,
    )  # fmt: skip
    return render_requirements(result.stdout.replace("\r\n", "\n"), lock)
