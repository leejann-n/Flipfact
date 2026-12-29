"""배포·서비스 경로에서는 트레이싱이 환경 변수와 상관없이 꺼진다 (Phase 11, ADR-054)."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import langsmith
import pytest
from langsmith import utils as langsmith_utils

from fakes_agent import TEXT, make_deps, make_retriever
from fakes_langsmith import CaptureSession
from flipfact.observability.tracing import force_tracing_off
from flipfact.service.analysis import AnalysisService
from flipfact.service.models import AnalysisRequest

ROOT = Path(__file__).resolve().parents[1]
SWITCHES = ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2")


@pytest.fixture
def switched_on(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """누가 배포 환경에 트레이싱 변수를 넣은 상황. 나가는 요청은 가짜 세션이 받는다."""
    for name in SWITCHES:
        monkeypatch.setenv(name, "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key")
    langsmith_utils.get_env_var.cache_clear()
    session = CaptureSession()
    client = langsmith.Client(
        api_url="https://langsmith.invalid",
        api_key="test-key",
        session=session,
        auto_batch_tracing=False,
    )
    langsmith.configure(client=client)
    yield session
    langsmith.configure(client=None, enabled=None)
    monkeypatch.undo()
    langsmith_utils.get_env_var.cache_clear()


def analyze(tmp_path: Path) -> None:
    service = AnalysisService(make_deps(make_retriever(tmp_path), None))
    service.analyze(AnalysisRequest(text=TEXT, mode="deterministic"))


def test_the_control_case_would_send_the_label_text(switched_on, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    """대조군: 끄지 않으면 LangGraph가 성분표를 그대로 보낸다. 아래 테스트가 헛돌지 않는 근거다."""
    analyze(tmp_path)

    assert "페녹시에탄올" in switched_on.sent


def test_forced_off_sends_nothing_even_with_the_variables_set(switched_on, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    force_tracing_off()

    analyze(tmp_path)

    assert not langsmith_utils.tracing_is_enabled()
    assert switched_on.bodies == []


def test_variables_set_after_the_switch_do_not_turn_it_on(
    switched_on, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:  # type: ignore[no-untyped-def]
    """Streamlit secrets는 앱이 뜬 뒤에 환경 변수가 될 수 있다."""
    force_tracing_off()
    for name in SWITCHES:
        monkeypatch.setenv(name, "true")
    langsmith_utils.get_env_var.cache_clear()

    analyze(tmp_path)

    assert switched_on.bodies == []


_CHILD = textwrap.dedent(
    """
    import os, runpy, sys, types

    sys.path.insert(0, sys.argv[1])
    page = types.ModuleType("flipfact.ui.page")

    def run():
        from langsmith import utils

        os.environ["LANGSMITH_TRACING"] = "true"  # secrets가 늦게 들어온 상황
        utils.get_env_var.cache_clear()
        print("ON" if utils.tracing_is_enabled() else "OFF")

    page.run = run
    sys.modules["flipfact.ui.page"] = page
    runpy.run_path(sys.argv[2], run_name="__main__")
    """
)


def test_the_deployed_entry_file_turns_tracing_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in SWITCHES:
        monkeypatch.setenv(name, "true")

    proc = subprocess.run(
        [sys.executable, "-c", _CHILD, str(ROOT / "src"), str(ROOT / "app" / "main.py")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "OFF"


@pytest.mark.parametrize(
    "path", ["app/main.py", "src/flipfact/api/runtime.py", "src/flipfact/mcp_server/server.py"]
)
def test_every_entry_that_handles_user_input_calls_the_switch(path: str) -> None:
    assert "force_tracing_off()" in (ROOT / path).read_text(encoding="utf-8")
