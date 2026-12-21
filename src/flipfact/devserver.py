"""로컬 서버(API·Streamlit)를 띄우는 명령을 만든다. 주소는 항상 127.0.0.1이고 바꿀 방법이 없다.

이유: 주소 없이 띄우면 모든 네트워크 인터페이스에 열려 외부 주소로도 접속된다. 키가 있는 서버라면
남이 내 키로 분석을 돌릴 수 있다(Phase 07 U7에서 한 번 있었던 일). 그래서 명령을 한 곳에서 만들고
`--host`·`--address` 옵션은 아예 받지 않는다.
`.streamlit/config.toml`에 넣지 않은 이유: Streamlit Community Cloud가 `server.address`를 어떻게
다루는지 문서로 확인하지 못했고, 잘못 넣으면 배포 앱이 접속 불가가 될 수 있다.
"""

import argparse
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from urllib.parse import urlparse

from flipfact import config

KINDS = ("api", "ui")
_UI_ENTRY = Path(__file__).resolve().parents[2] / "app" / "main.py"
_API_URL_ENV = "FLIPFACT_API_URL"
_LOOPBACK_NAMES = ("127.0.0.1", "localhost")


def build_command(kind: str, port: int | None = None) -> list[str]:
    """서버 실행 명령. 주소는 `config.LOCAL_SERVER_HOST` 하나뿐이다."""
    if kind not in KINDS:
        raise ValueError(f"종류는 {KINDS} 중 하나여야 한다: {kind!r}")
    if port is None:
        port = config.LOCAL_API_PORT if kind == "api" else config.LOCAL_UI_PORT
    if not config.LOCAL_PORT_MIN <= port <= 65535:
        raise ValueError(f"포트는 {config.LOCAL_PORT_MIN}~65535여야 한다: {port}")
    host = config.LOCAL_SERVER_HOST
    if kind == "api":
        return [
            sys.executable, "-m", "uvicorn", "flipfact.api.main:app",
            "--host", host, "--port", str(port),
        ]  # fmt: skip
    return [
        sys.executable, "-m", "streamlit", "run", str(_UI_ENTRY),
        "--server.address", host, "--server.port", str(port),
        "--server.headless", "true", "--browser.gatherUsageStats", "false",
    ]  # fmt: skip


def build_env(base: Mapping[str, str], api_url: str | None) -> dict[str, str]:
    """실행 환경. `api_url`이 있으면 UI가 그 API를 HTTP로 부른다(루프백 주소만 허용)."""
    env = dict(base)
    env.pop(_API_URL_ENV, None)  # 이전 셸에서 남은 값이 섞이지 않게 한다
    if api_url is not None:
        host = urlparse(api_url).hostname
        if host not in _LOOPBACK_NAMES:
            raise ValueError(f"API 주소는 127.0.0.1(또는 localhost)만 쓸 수 있다: {host!r}")
        env[_API_URL_ENV] = api_url
    return env


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="로컬 서버를 127.0.0.1로만 띄운다")
    parser.add_argument("kind", choices=KINDS, help="api: FastAPI, ui: Streamlit")
    parser.add_argument("--port", type=int, default=None, help="기본값은 config에 있다")
    parser.add_argument(
        "--api-url",
        default=None,
        help="ui만. 주면 UI가 이 API를 HTTP로 부른다(127.0.0.1 주소만)",
    )
    return parser.parse_args(list(argv))
