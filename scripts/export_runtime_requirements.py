"""uv.lock에서 배포용 app/requirements.txt를 다시 만든다 (U6c). 테스트가 일치를 본다."""

import tomllib
from pathlib import Path

from flipfact.deploy.requirements import export_runtime_requirements

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    text = export_runtime_requirements(lock, cwd=ROOT)
    (ROOT / "app" / "requirements.txt").write_text(text, encoding="utf-8", newline="\n")
    print(f"app/requirements.txt 생성 ({len(text.splitlines())}줄)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
