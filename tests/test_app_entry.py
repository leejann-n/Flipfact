"""배포 진입 파일(`app/main.py`)이 프로젝트를 설치하지 않은 환경에서도 `flipfact`를 불러오는지 본다.

Streamlit Community Cloud는 `app/requirements.txt`의 외부 패키지만 설치하고 `src/` 아래의
`flipfact` 패키지 자체는 설치하지 않는다(2026-12-22 두 번째 배포 실패, ModuleNotFoundError).
개발 환경은 `flipfact`가 편집 설치(`.pth`로 src를 경로에 올림)되어 있어서
이 빈틈이 테스트에 안 보였다.
그래서 자식 프로세스에서 src 경로를 빼고(= 설치 안 된 환경) 진입 파일을 실행한다.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 자식 프로세스에서 돌리는 코드. 인자: src 경로, 진입 파일 경로.
_CHILD = textwrap.dedent(
    """
    import os, runpy, sys, types

    src, entry = sys.argv[1], sys.argv[2]
    norm = lambda p: os.path.normcase(os.path.realpath(p))  # noqa: E731
    sys.path[:] = [p for p in sys.path if norm(p) != norm(src)]

    # 대조: 이 환경에서는 프로젝트가 정말 설치되어 있지 않다
    try:
        import flipfact
    except ModuleNotFoundError:
        pass
    else:
        sys.exit("깨끗한 환경이 아니다: flipfact가 이미 불러와진다 " + flipfact.__file__)

    # 화면 코드(run)만 가짜로 바꾼다. `flipfact` 패키지를 찾는 일은 진짜로 한다.
    calls = []
    page = types.ModuleType("flipfact.ui.page")
    page.run = lambda: calls.append("run")
    sys.modules["flipfact.ui.page"] = page

    runpy.run_path(entry, run_name="__main__")

    import flipfact
    assert calls == ["run"], calls
    assert norm(flipfact.__file__).startswith(norm(src)), flipfact.__file__
    print("OK")
    """
)


def _run_entry(cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-c", _CHILD, str(ROOT / "src"), str(ROOT / "app" / "main.py")],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_entry_file_imports_flipfact_without_the_project_installed(tmp_path: Path) -> None:
    # 작업 폴더도 저장소 밖으로 둬서, 현재 폴더 덕분에 import가 되는 일이 없게 한다
    proc = _run_entry(tmp_path)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.strip().endswith("OK")


def test_the_clean_environment_check_itself_works(tmp_path: Path) -> None:
    """대조군: 진입 파일을 거치지 않으면 같은 환경에서 import가 실패한다."""
    code = _CHILD.replace(
        'runpy.run_path(entry, run_name="__main__")',
        "import flipfact  # 진입 파일 없이 바로 불러오기",
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-c", code, str(ROOT / "src"), str(ROOT / "app" / "main.py")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    assert proc.returncode != 0
    assert "ModuleNotFoundError" in proc.stderr
