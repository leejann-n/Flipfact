"""로컬 서버 실행 명령 테스트: 주소는 항상 127.0.0.1이고 바꿀 방법이 없어야 한다.

배경(Phase 07 U7): Streamlit을 주소 없이 띄우면 모든 네트워크 인터페이스에 열려 외부 주소로도
접속된다. 키가 있는 서버에서 이런 일이 없도록 실행 명령을 한 곳에서 만든다.
"""

from pathlib import Path

import pytest

from flipfact import config
from flipfact.devserver import build_command, build_env, parse_args

ROOT = Path(__file__).resolve().parents[1]


def _flag_value(cmd: list[str], flag: str) -> str:
    return cmd[cmd.index(flag) + 1]


def test_api_command_binds_to_loopback_only() -> None:
    cmd = build_command("api", 8123)
    assert _flag_value(cmd, "--host") == "127.0.0.1"
    assert _flag_value(cmd, "--port") == "8123"
    assert "flipfact.api.main:app" in cmd
    assert "0.0.0.0" not in " ".join(cmd)


def test_ui_command_binds_to_loopback_only() -> None:
    cmd = build_command("ui", 8124)
    assert _flag_value(cmd, "--server.address") == "127.0.0.1"
    assert _flag_value(cmd, "--server.port") == "8124"
    assert _flag_value(cmd, "--server.headless") == "true"
    assert _flag_value(cmd, "--browser.gatherUsageStats") == "false"
    assert Path(cmd[cmd.index("run") + 1]).name == "main.py"
    assert "0.0.0.0" not in " ".join(cmd)


def test_default_ports_come_from_config() -> None:
    assert _flag_value(build_command("api"), "--port") == str(config.LOCAL_API_PORT)
    assert _flag_value(build_command("ui"), "--server.port") == str(config.LOCAL_UI_PORT)


def test_the_host_constant_is_loopback() -> None:
    assert config.LOCAL_SERVER_HOST == "127.0.0.1"


@pytest.mark.parametrize("port", [0, 80, 1023, 65536, -1])
def test_ports_outside_the_unprivileged_range_are_rejected(port: int) -> None:
    with pytest.raises(ValueError, match="포트"):
        build_command("api", port)


def test_unknown_kind_is_rejected() -> None:
    with pytest.raises(ValueError):
        build_command("worker", 8000)


@pytest.mark.parametrize("flag", ["--host", "--address", "--server.address", "--bind"])
def test_the_address_cannot_be_overridden_from_the_command_line(
    flag: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        parse_args(["api", flag, "0.0.0.0"])


def test_parse_args_accepts_kind_and_port() -> None:
    args = parse_args(["ui", "--port", "8600"])
    assert (args.kind, args.port) == ("ui", 8600)


def test_ui_env_gets_the_api_url_only_for_loopback_hosts() -> None:
    env = build_env({"PATH": "x"}, "http://127.0.0.1:8000")
    assert env["FLIPFACT_API_URL"] == "http://127.0.0.1:8000"
    assert build_env({"PATH": "x"}, "http://localhost:8000")["FLIPFACT_API_URL"]
    for bad in ("http://example.com:8000", "http://0.0.0.0:8000", "http://192.168.0.5:8000"):
        with pytest.raises(ValueError, match="127.0.0.1"):
            build_env({}, bad)


def test_env_keeps_the_rest_of_the_environment_and_does_not_mutate_the_input() -> None:
    base = {"A": "1"}
    env = build_env(base, None)
    assert env["A"] == "1" and "FLIPFACT_API_URL" not in env
    assert base == {"A": "1"}


def test_env_removes_an_inherited_api_url_when_none_is_given() -> None:
    """이전 셸에서 남은 FLIPFACT_API_URL이 직접 모드 실행에 섞이지 않게 한다."""
    env = build_env({"FLIPFACT_API_URL": "http://example.com"}, None)
    assert "FLIPFACT_API_URL" not in env


def test_streamlit_config_file_does_not_set_the_address() -> None:
    """Community Cloud가 server.address를 어떻게 다루는지 문서로 확인하지 못했다. 넣지 않는다."""
    text = (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert "address" not in text.lower()
