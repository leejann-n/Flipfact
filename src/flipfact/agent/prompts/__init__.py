"""프롬프트 파일 로더. 프롬프트는 코드에 두지 않고 버전이 붙은 .md 파일로 관리한다."""

from pathlib import Path

PROMPT_DIR = Path(__file__).parent


def load_prompt(name: str) -> str:
    """`draft_report_v1`처럼 확장자 없는 이름으로 읽는다. 없으면 FileNotFoundError."""
    return (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8")
