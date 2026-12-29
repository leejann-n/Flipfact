"""요청별 비용 기록(원장): 요청 id·비용·호출 수만 남긴다. 입력 내용은 남기지 않는다.

목적: 하루 비용 상한이 실제로 동작하는지 사후에 확인한다(ADR-036 후속).
- 시간(ms)과 노드별 비용도 숫자로만 남긴다(ADR-054).
- 기록 단위는 요청 1건당 JSONL 1줄. 필드는 `LedgerEntry`가 고정하고, 모르는 필드는 모델이 거부한다.
- 남기지 않는 것: 성분표 텍스트, 사진, 세션 id, 프로필·알레르기, 리포트 본문, 질문.
  (웹 서비스는 사용자 입력 로그를 쓰지 않는다는 ADR-036과 같은 원칙이다.)
- 같은 줄을 `echo`(표준 출력)에도 남긴다. 배포 환경은 파일이 재시작·수면 때 사라진다.
- 기록이 실패해도 요청은 실패시키지 않는다(경고 로그만 남긴다).
- 비용은 단가표로 계산한 **추정**이다. 청구액과 다를 수 있어서 콘솔 사용량과 사람이 대조해야 한다.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from flipfact import config

logger = logging.getLogger(__name__)

Outcome = Literal["ok", "aborted", "error"]


class LedgerEntry(BaseModel):
    """요청 1건의 비용 기록. 사용자 입력이 들어갈 수 있는 필드는 없다."""

    model_config = ConfigDict(extra="forbid")

    time: str  # 요청이 끝난 시각 (KST, ISO 8601)
    request_id: str  # 비용 계측기의 run id. 사용자·세션과 무관한 무작위 값
    kind: Literal["text", "photo", "ask"]
    granted_mode: Literal["full", "deterministic"]
    degraded_reason: str | None  # 한도 때문에 AI 없이 내려갔다면 그 이유 코드
    outcome: Outcome  # ok: 결과를 냈다, aborted: 스트림을 중간에 닫았다, error: 예외로 끝났다
    calls: dict[str, int]  # 노드별 모델 호출 수 (ocr / draft_report / verify / supervisor / …)
    input_tokens: int
    output_tokens: int
    cost_usd: float  # 이 요청의 추정 비용
    budget_usd: float  # 허가가 준 이 요청의 예산
    budget_blocked_calls: int  # 비용 가드가 호출 전에 멈춘 횟수
    day_spent_usd: float  # 이 요청을 정산한 뒤의 오늘 합계(한도 계산기와 같은 값)
    # 아래 셋은 ADR-054. 키는 `config.LEDGER_NODES`의 이름만 쓰고 값은 숫자다
    total_ms: int | None = None  # 서비스가 이 요청을 처리한 시간(화면이 그리는 시간은 뺀다)
    node_ms: dict[str, int] = {}  # 노드별 시간. 재작성으로 여러 번 돈 노드는 합친다
    node_cost_usd: dict[str, float] = {}  # 노드별 추정 비용


class RequestLedger:
    def __init__(
        self,
        path: Path | None = None,
        echo: Callable[[str], None] | None = None,
    ) -> None:
        self._path = path
        self._echo = echo
        self._lock = threading.Lock()

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def has_echo(self) -> bool:
        return self._echo is not None

    def record(self, entry: LedgerEntry) -> None:
        line = entry.model_dump_json()
        with self._lock:
            self._write_file(line)
            self._write_echo(line)

    def _write_file(self, line: str) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
        except OSError as error:
            logger.warning("원장 파일에 쓰지 못했다(요청은 계속한다): %s", error)

    def _write_echo(self, line: str) -> None:
        if self._echo is None:
            return
        try:
            self._echo(config.SERVICE_LEDGER_ECHO_PREFIX + line)
        except OSError as error:
            logger.warning("원장 표준 출력에 쓰지 못했다(요청은 계속한다): %s", error)


def stdout_echo(line: str) -> None:
    print(line, flush=True)


def ledger_from_setting(value: str | None) -> RequestLedger:
    """`FLIPFACT_COST_LEDGER` 값으로 원장을 만든다. 비우면 기본 경로, "off"면 파일 기록만 끈다."""
    text = (value or "").strip()
    if not text:
        path: Path | None = config.SERVICE_LEDGER_PATH
    elif text.lower() == config.SERVICE_LEDGER_OFF:
        path = None
    else:
        path = Path(text)
    return RequestLedger(path, echo=stdout_echo)
