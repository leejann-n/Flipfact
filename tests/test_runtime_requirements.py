"""배포용 `app/requirements.txt` (Streamlit Community Cloud가 진입 파일 폴더에서 먼저 찾는다).

런타임에 필요한 패키지만 담고, CPU 전용 PyTorch 휠은 주소로 직접 지정한다. 인덱스를 추가하면 uv의
첫 인덱스 우선 규칙 때문에 PyTorch 인덱스의 옛 패키지가 PyPI 것을 가려 설치가 풀리지 않는다.
"""

import re
import shutil
import tomllib
from pathlib import Path

import pytest

from flipfact.deploy.requirements import export_runtime_requirements, render_requirements

ROOT = Path(__file__).resolve().parents[1]
COMMITTED = ROOT / "app" / "requirements.txt"
LOCK = {
    "package": [
        {"name": "torch", "version": "2.15.0", "source": {"registry": "https://pypi.org/simple"}},
        {
            "name": "torch",
            "version": "2.16.0+cpu",
            "source": {"registry": "https://download.pytorch.org/whl/cpu"},
            "wheels": [
                {
                    "url": "https://h/torch-2.16.0%2Bcpu-cp312-cp312-manylinux_2_28_aarch64.whl",
                    "hash": "sha256:aaa",
                },
                {
                    "url": "https://h/torch-2.16.0%2Bcpu-cp312-cp312-manylinux_2_28_x86_64.whl",
                    "hash": "sha256:bbb",
                },
                {
                    "url": "https://h/torch-2.16.0%2Bcpu-cp313-cp313-manylinux_2_28_x86_64.whl",
                    "hash": "sha256:ccc",
                },
            ],
        },
    ]
}
EXPORT = (
    "numpy==2.5.5\n    # via flipfact\n"
    "torch==2.15.0 ; sys_platform != 'linux'\n    # via flipfact\n"
    "torch==2.16.0+cpu ; sys_platform == 'linux'\n    # via flipfact\n"
    "yarl==1.0\n"
)


def test_the_linux_torch_line_points_at_the_cpu_wheel_with_its_hash() -> None:
    text = render_requirements(EXPORT, LOCK)

    assert (
        "torch @ https://h/torch-2.16.0%2Bcpu-cp312-cp312-manylinux_2_28_x86_64.whl#sha256=bbb"
        " ; sys_platform == 'linux' and platform_machine == 'x86_64'"
    ) in text
    assert "2.16.0+cpu" not in text.replace("%2Bcpu", "")
    assert "torch==2.15.0 ; sys_platform != 'linux'" in text  # 다른 플랫폼 줄은 그대로
    assert "numpy==2.5.5" in text and "yarl==1.0" in text
    assert "--index-url" not in text and "--extra-index-url" not in text


def test_a_lock_without_the_cpu_wheel_is_an_error() -> None:
    lock = {"package": [LOCK["package"][0]]}

    with pytest.raises(ValueError, match="torch"):
        render_requirements(EXPORT, lock)


def _names(text: str) -> set[str]:
    found = set()
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(==|@)", line)
        if match:
            found.add(match.group(1).lower().replace("_", "-"))
    return found


def test_committed_requirements_have_the_runtime_packages_only() -> None:
    names = _names(COMMITTED.read_text(encoding="utf-8"))

    needed = {"streamlit", "anthropic", "chromadb", "sentence-transformers", "torch", "langgraph"}
    needed |= {"fastapi", "python-multipart", "rapidfuzz", "pillow", "pyyaml", "httpx", "numpy"}
    assert needed <= names, needed - names
    # 개발·평가 전용: 설치 크기와 시간만 늘린다 (pandas는 streamlit이 요구하므로 해당 없음)
    unwanted = {"pytest", "ruff", "mypy", "matplotlib", "ipykernel", "rapidocr", "openai"}
    assert not unwanted & names, unwanted & names
    assert not [n for n in names if n.startswith("nvidia-") or n == "triton"]  # CUDA 라이브러리


def test_committed_requirements_pin_the_cpu_torch_for_linux() -> None:
    text = COMMITTED.read_text(encoding="utf-8")

    assert re.search(
        r"torch @ https://\S+cpu\S+x86_64\.whl#sha256=[0-9a-f]{64} ; sys_platform == 'linux'", text
    )
    assert "--extra-index-url" not in text


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv가 필요하다")
def test_committed_requirements_match_the_lock_file() -> None:
    """uv.lock을 바꿨는데 requirements를 다시 만들지 않으면 여기서 걸린다."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    expected = export_runtime_requirements(lock, cwd=ROOT)

    assert COMMITTED.read_text(encoding="utf-8").replace("\r\n", "\n") == expected, (
        "app/requirements.txt가 uv.lock과 다르다. "
        "`uv run python scripts/export_runtime_requirements.py`로 다시 만든다."
    )
