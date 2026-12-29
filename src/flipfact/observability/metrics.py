"""원장(JSONL)을 읽어 지연 p50/p95와 비용을 요약한다 (Phase 11, ADR-054).

    uv run python -m flipfact.observability.metrics <원장 파일 또는 배포 로그 파일> ...

배포 로그에서 복사한 `[ledger] {...}` 줄도 그대로 읽는다. 다른 줄은 건너뛴다.
백분위는 nearest-rank다(값을 정렬해 올림(q × n)번째). 표본이 적으면 p95는 최댓값에 가깝다.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from flipfact import config
from flipfact.observability.ledger import LedgerEntry


class NodeStats(BaseModel):
    node: str
    n: int  # 이 노드의 시간이 있는 요청 수
    p50: int | None
    p95: int | None
    cost_mean: float  # 묶음의 요청당 평균 비용 (안 돈 요청은 0)


class GroupStats(BaseModel):
    kind: str
    mode: str
    llm_called: bool
    n: int
    total_p50: int | None
    total_p95: int | None
    cost_mean: float
    cost_max: float
    nodes: list[NodeStats]


class Summary(BaseModel):
    groups: list[GroupStats]
    excluded: int  # 실패했거나 한도·장애로 AI 없이 내려간 요청


def percentile(values: Sequence[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def read_entries(paths: Sequence[Path]) -> list[LedgerEntry]:
    entries = []
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            _, found, after = line.partition(config.SERVICE_LEDGER_ECHO_PREFIX)
            body = after if found else line
            if body.startswith("{"):
                entries.append(LedgerEntry.model_validate_json(body))
    return entries


def summarize(entries: Sequence[LedgerEntry]) -> Summary:
    used = [e for e in entries if e.outcome == "ok" and e.degraded_reason is None]
    groups: dict[tuple[str, str, bool], list[LedgerEntry]] = {}
    for e in used:
        groups.setdefault((e.kind, e.granted_mode, bool(e.calls)), []).append(e)
    return Summary(
        groups=[_group(key, rows) for key, rows in sorted(groups.items())],
        excluded=len(entries) - len(used),
    )


def _group(key: tuple[str, str, bool], rows: list[LedgerEntry]) -> GroupStats:
    kind, mode, llm_called = key
    totals = [e.total_ms for e in rows if e.total_ms is not None]
    costs = [e.cost_usd for e in rows]
    names = {n for e in rows for n in (*e.node_ms, *e.node_cost_usd)}
    return GroupStats(
        kind=kind,
        mode=mode,
        llm_called=llm_called,
        n=len(rows),
        total_p50=percentile(totals, 0.50) if totals else None,
        total_p95=percentile(totals, 0.95) if totals else None,
        cost_mean=sum(costs) / len(costs),
        cost_max=max(costs),
        nodes=[_node(name, rows) for name in sorted(names)],
    )


def _node(name: str, rows: list[LedgerEntry]) -> NodeStats:
    times = [e.node_ms[name] for e in rows if name in e.node_ms]
    return NodeStats(
        node=name,
        n=len(times),
        p50=percentile(times, 0.50) if times else None,
        p95=percentile(times, 0.95) if times else None,
        cost_mean=sum(e.node_cost_usd.get(name, 0.0) for e in rows) / len(rows),
    )


def format_report(summary: Summary) -> str:
    lines = [
        "| 종류 | 모드 | n | LLM 호출 | p50 ms | p95 ms | 평균 비용 $ | 최대 비용 $ |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for g in summary.groups:
        lines.append(
            f"| {g.kind} | {g.mode} | {g.n} | {'있음' if g.llm_called else '없음'} "
            f"| {_ms(g.total_p50)} | {_ms(g.total_p95)} | {g.cost_mean:.5f} | {g.cost_max:.5f} |"
        )
    for g in summary.groups:
        title = f"{g.kind} / {g.mode} / LLM 호출 {'있음' if g.llm_called else '없음'}"
        lines += ["", f"### {title}", "", "| 노드 | n | p50 ms | p95 ms | 요청당 평균 $ |"]
        lines.append("|---|---|---|---|---|")
        lines += [
            f"| {x.node} | {x.n} | {_ms(x.p50)} | {_ms(x.p95)} | {x.cost_mean:.5f} |"
            for x in g.nodes
        ]
    lines += ["", f"제외한 요청(실패, AI 없이 내려간 것): {summary.excluded}건"]
    return "\n".join(lines)


def _ms(value: int | None) -> str:
    return "-" if value is None else str(value)


def main(argv: Sequence[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    print(format_report(summarize(read_entries([Path(a) for a in argv]))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
