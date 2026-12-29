"""요청 하나의 시간 재기: 전체 시간과 노드별 시간 (ADR-054).

서비스 스트림은 노드가 하나 끝날 때마다 이벤트를 낸다. 그래서 "다음 이벤트를 받기까지 걸린 시간"이
그 노드의 시간이다. 받는 쪽(화면)이 이벤트 사이에 쓰는 시간은 재지 않는다.
시간은 숫자로만 남기고, 노드 이름은 `config.LEDGER_NODES`에 있는 것만 받는다.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from flipfact import config

Clock = Callable[[], float]


class Span:
    """잰 구간 하나. 구간이 끝난 뒤 어느 노드의 시간인지 `node`에 적는다(모르면 비운다)."""

    node: str | None = None


class RequestTimer:
    def __init__(self, clock: Clock = time.perf_counter) -> None:
        self._clock = clock
        self._total = 0.0
        self._nodes: dict[str, float] = {}

    @contextmanager
    def measure(self) -> Iterator[Span]:
        span, began = Span(), self._clock()
        try:
            yield span
        finally:  # 예외로 끝나도 걸린 시간은 남긴다
            elapsed = self._clock() - began
            self._total += elapsed
            if span.node in config.LEDGER_NODES:
                self._nodes[span.node] = self._nodes.get(span.node, 0.0) + elapsed

    @property
    def total_ms(self) -> int:
        return round(self._total * 1000)

    @property
    def node_ms(self) -> dict[str, int]:
        return {node: round(seconds * 1000) for node, seconds in self._nodes.items()}


def known_nodes(values: dict[str, float]) -> dict[str, float]:
    return {node: value for node, value in values.items() if node in config.LEDGER_NODES}
