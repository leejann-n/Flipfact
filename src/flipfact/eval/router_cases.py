"""라우터 평가 사례: dev(JSONL)와 사람이 채우는 test 양식(CSV)."""

import csv
import io
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from flipfact.router.intents import DESCRIPTIONS, INTENTS, Intent

FORM_COLUMNS = ("번호", "의도", "의도 설명", "문장")


class RouterCase(BaseModel):
    text: str
    intent: Intent
    source: Literal["human", "ai"]


def load_dev(path: Path) -> list[RouterCase]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [RouterCase.model_validate_json(line) for line in lines if line.strip()]


def write_test_form(path: Path, *, per_intent: int) -> None:
    """의도 칸은 채우고 문장 칸은 비운 양식. 엑셀에서 열리게 BOM을 붙인다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(FORM_COLUMNS)
        rows = [intent for intent in INTENTS for _ in range(per_intent)]
        for number, intent in enumerate(rows, start=1):
            writer.writerow([number, intent, DESCRIPTIONS[intent], ""])


def load_test_form(path: Path) -> list[RouterCase]:
    """문장이 채워진 행만 사람 사례로 읽는다. 엑셀이 저장한 cp949도 읽는다."""
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp949")
    cases = [
        RouterCase(text=row["문장"].strip(), intent=row["의도"], source="human")
        for row in csv.DictReader(io.StringIO(text))
        if (row["문장"] or "").strip()
    ]
    keys = ["".join(c.text.split()) for c in cases]
    if len(set(keys)) != len(keys):
        raise ValueError("test 양식에 중복된 문장이 있다")
    return cases
