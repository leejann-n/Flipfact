"""로컬 서버를 127.0.0.1로만 띄운다. 주소를 바꾸는 옵션은 없다.

실행: uv run python scripts/serve_local.py api [--port 8000]
      uv run python scripts/serve_local.py ui  [--port 8501] [--api-url http://127.0.0.1:8000]
중지: Ctrl+C
"""

import os
import subprocess
import sys

from flipfact import config
from flipfact.devserver import build_command, build_env, parse_args


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    if args.api_url and args.kind != "ui":
        raise SystemExit("--api-url은 ui에서만 쓴다")
    command = build_command(args.kind, args.port)
    env = build_env(os.environ, args.api_url)
    port = (
        command[command.index("--port") + 1]
        if args.kind == "api"
        else command[command.index("--server.port") + 1]
    )
    print(
        f"[serve_local] {args.kind} 서버: http://{config.LOCAL_SERVER_HOST}:{port}  (Ctrl+C로 중지)"
    )
    return subprocess.call(command, env=env)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
