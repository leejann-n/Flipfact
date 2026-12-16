# ruff: noqa: E501  (한국어 설명 줄 길이)
"""verify의 문제 목록과 재시도 사유를 JSONL로 남긴다. LLM을 쓰지 않는다.

왜 남기나: 첫 실제 호출에서 재시도가 한 번 있었는데 무엇을 잡았는지 남은 기록이 없어 사례로 쓸 수 없었다.
결과 리포트에는 최종 통과한 문장만 남기 때문이다. 검증이 한 번 돌 때마다 한 줄씩 남기고, 마지막에
리포트에서 빠진 문장·고정 문장으로 채운 항목을 한 줄 더 남긴다. 키와 프롬프트 본문은 남기지 않는다.
이 파일은 `data/processed/`(gitignore)에 쌓인다. 문장 본문은 성분표에 대한 설명이다.
"""

import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from flipfact.agent.models import Claim
from flipfact.agent.verify import Issue


def _write(path: Path, record: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"time": datetime.now().isoformat(timespec="seconds"), **record}
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def log_verify_round(
    path: Path,
    run_id: str,
    *,
    attempt: int,
    llm_check_ran: bool,
    will_retry: bool,
    issues: Sequence[Issue],
    claims: Sequence[Claim],
) -> None:
    """검증 한 번의 결과. 문제가 없어도 남긴다(몇 번째 시도에서 통과했는지 알 수 있다)."""
    rows = [
        {
            "code": i.code,
            "claim_index": i.claim_index,
            "claim_text": claims[i.claim_index].text if i.claim_index is not None else None,
            "message": i.message,
            "evidence_id": i.evidence_id,
        }
        for i in issues
    ]
    _write(
        path,
        {
            "run_id": run_id,
            "event": "verify",
            "attempt": attempt,
            "llm_check_ran": llm_check_ran,
            "will_retry": will_retry,
            "issue_codes": sorted({i.code for i in issues}),
            "issues": rows,
        },
    )


def log_finalize(path: Path, run_id: str, *, kept: int, fixed: int, notes: Sequence[str]) -> None:
    """최종 리포트에 무엇이 남았는가: 남은 LLM 문장 수, 고정 문장 수, 제외·보충 기록."""
    _write(
        path,
        {
            "run_id": run_id,
            "event": "finalize",
            "llm_claims": kept,
            "fixed_claims": fixed,
            "notes": list(notes),
        },
    )
