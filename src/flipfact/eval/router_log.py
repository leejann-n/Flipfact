"""라우터 실험의 실행 기록: 안마다의 튜닝 회차, 비용, test 실행 (ADR-002)."""

import csv
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from flipfact import config


class RunRow(BaseModel):
    time: str
    run_id: str
    commit: str
    kind: Literal["check", "tune", "test"]
    arm: str
    round: int | None = None  # tune만. 0은 처음 작성한 것
    cost_usd: float = 0.0
    correct: int | None = None
    total: int | None = None
    note: str = ""  # tune: 이번 회차에 무엇을 바꿨는지
    followup_correct: int | None = None
    followup_total: int | None = None
    latency_p50: float | None = None  # 라우터 문장 한 건 (초)
    latency_p95: float | None = None
    cost_per_request: float | None = None


FIELDS = tuple(RunRow.model_fields)


def read_rows(path: Path) -> list[RunRow]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return [
            RunRow.model_validate({k: v for k, v in row.items() if v != ""})
            for row in csv.DictReader(handle)
        ]


def write_row(path: Path, row: RunRow) -> None:
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, FIELDS, lineterminator="\n")
        if new:
            writer.writeheader()
        writer.writerow(row.model_dump())


def dev_spent(rows: Sequence[RunRow]) -> float:
    return sum(r.cost_usd for r in rows if r.kind != "test")


def check_allowed(rows: Sequence[RunRow], *, kind: str, arm: str, round_: int | None) -> None:
    """실행 전에 규칙을 확인한다. 어긋나면 ValueError."""
    if kind == "test":
        if any(r.kind == "test" for r in rows):
            raise ValueError("test 실행 기록이 이미 있다")
        return
    if kind != "tune":
        return
    done = [r.round for r in rows if r.kind == "tune" and r.arm == arm]
    if round_ is None or round_ != len(done):
        raise ValueError(f"{arm}의 다음 회차는 {len(done)}이다")
    if round_ > config.ROUTER_MAX_TUNING_ROUNDS:
        raise ValueError(f"튜닝은 안마다 {config.ROUTER_MAX_TUNING_ROUNDS}회까지다")
