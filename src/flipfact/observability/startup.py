"""시작 로그 `[startup]` 한 줄: 앱이 뜨는 데 얼마나 걸렸고 메모리를 얼마나 쓰는지.

배포 환경(Streamlit Cloud)은 시간·메모리를 따로 보여 주지 않아서, 로그 한 줄로 확인할 수 있게 한다.
남기는 것은 고정된 칸뿐이다(데이터 준비 결과, 시간 3개, 메모리 2개). 입력 내용·비밀 값·경로는
들어갈 자리가 없다. 데이터 준비 결과는 알려진 단어만 허용하고 나머지는 `unknown`으로 적는다.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from flipfact import config
from flipfact.observability.ledger import stdout_echo

NOT_AVAILABLE = "n/a"
_KB_PER_MB = 1024
_STATUS_LINE = r"^{key}:\s+(\d+)\s+kB\s*$"


def read_memory_mb(
    status_text: str | None = None, *, status_path: Path = config.STARTUP_PROC_STATUS_PATH
) -> tuple[float | None, float | None]:
    """(지금 쓰는 메모리 RSS, 최대로 쓴 메모리) MB. 리눅스의 `/proc/self/status`만 읽는다.

    그 파일이 없거나(윈도우·맥) 읽지 못하면 `None`이다. 시작을 막는 일은 없다.
    """
    if status_text is None:
        try:
            status_text = status_path.read_text(encoding="ascii", errors="replace")
        except OSError:
            return None, None
    return _kb_field(status_text, "VmRSS"), _kb_field(status_text, "VmHWM")


def _kb_field(text: str, key: str) -> float | None:
    match = re.search(_STATUS_LINE.format(key=key), text, flags=re.MULTILINE)
    return int(match.group(1)) / _KB_PER_MB if match else None


class StartupTimer:
    """시작 단계별 시간과 전체 시간을 잰다. 시계는 바꿔 끼울 수 있다(테스트)."""

    def __init__(self, clock: Callable[[], float] = time.perf_counter) -> None:
        self._clock = clock
        self._start = clock()
        self._seconds: dict[str, float] = {}

    @contextmanager
    def phase(self, name: str) -> Iterator[None]:
        began = self._clock()
        try:
            yield
        finally:  # 단계가 실패해도 걸린 시간은 남긴다
            self._seconds[name] = self._clock() - began

    def seconds(self, name: str) -> float | None:
        return self._seconds.get(name)

    def finish(
        self,
        data_status: str,
        *,
        echo: Callable[[str], None] = stdout_echo,
        memory: Callable[[], tuple[float | None, float | None]] = read_memory_mb,
    ) -> str:
        """줄을 만들어 `echo`로 한 번 내보내고 그 줄을 돌려준다. 메모리를 못 읽어도 줄은 나간다."""
        total = self._clock() - self._start
        try:
            rss, peak = memory()
        except Exception:  # 로그 때문에 앱이 안 뜨면 안 된다
            rss, peak = None, None
        line = format_startup_line(
            data_status, self.seconds("data"), self.seconds("model"), total, rss, peak
        )
        try:
            echo(line)
        except OSError:
            pass
        return line


def format_startup_line(
    data_status: str,
    data_seconds: float | None,
    model_seconds: float | None,
    total_seconds: float | None,
    rss_mb: float | None,
    peak_mb: float | None,
) -> str:
    status = data_status if data_status in config.STARTUP_DATA_STATUSES else "unknown"
    return (
        f"{config.STARTUP_LOG_PREFIX}data={status}"
        f" data_s={_seconds(data_seconds)} model_s={_seconds(model_seconds)}"
        f" total_s={_seconds(total_seconds)} rss_mb={_mb(rss_mb)} peak_mb={_mb(peak_mb)}"
    )


def _seconds(value: float | None) -> str:
    return NOT_AVAILABLE if value is None else f"{value:.1f}"


def _mb(value: float | None) -> str:
    return NOT_AVAILABLE if value is None else f"{value:.0f}"
