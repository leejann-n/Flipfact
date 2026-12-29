"""라우터 평가 사례(JSONL). dev와 test 모두 AI가 작성했다(ADR-002)."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from flipfact.router.intents import Intent


class RouterCase(BaseModel):
    text: str
    intent: Intent
    source: Literal["ai"]


def load_cases(path: Path) -> list[RouterCase]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [RouterCase.model_validate_json(line) for line in lines if line.strip()]
