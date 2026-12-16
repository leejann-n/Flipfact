# ruff: noqa: E501  (한국어 설명 줄 길이)
"""verify의 문제 목록과 재시도 사유를 JSONL로 남긴다. LLM을 쓰지 않는다.

왜 남기나: 첫 실제 호출에서 재시도가 한 번 있었는데 무엇을 잡았는지 남은 기록이 없어 사례로 쓸 수 없었다.
결과 리포트에는 최종 통과한 문장만 남기기 때문이다. 한 실행은 아래 순서로 한 줄씩 남는다.

1. `draft_start`: 첫 초안을 쓰기 전의 근거 목록 전체(id, 출처 종류, 본문, 확신도). judge가 본 근거를 다시 볼 수 있다.
2. `verify`: 시도마다 한 줄. **초안의 모든 문장**(걸리지 않은 문장 포함), 문제 목록, judge가 판정한 문장과
   판정 전부(통과 포함, 판정이 빠진 문장은 `supported: null`).
3. `finalize`: 최종 리포트의 문장 전부(고정 문장은 `origin: fixed`)와 제외·보충 기록.

버전 2(`log_version`)에서 `draft_start`, `claims`, `judged_indices`, `verdicts`, `final_claims`가 늘었다.
기존 필드는 그대로라서 버전 1 줄을 읽던 코드는 계속 읽힌다. 키와 프롬프트 본문은 남기지 않는다.
이 파일은 `data/processed/`(gitignore)에 쌓인다. 문장 본문은 성분표에 대한 설명이다.

한계: 재시도마다 LLM이 초안 전체를 새로 쓰므로, 어느 문장이 어느 문장을 대체했는지는 기록되지 않는다.
시도 사이의 짝은 읽는 쪽이 "같은 근거 id를 인용했는가"로 맞춘다(LLM이 보고한 짝이 아니다).
"""

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path

from flipfact.agent.models import Claim, EvidenceItem
from flipfact.agent.verify import Issue, Verdict

LOG_VERSION = 2


def _write(path: Path, record: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "log_version": LOG_VERSION,
        **record,
    }
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _claim_rows(claims: Sequence[Claim]) -> list[dict[str, object]]:
    return [
        {
            "index": i,
            "text": c.text,
            "polarity": c.polarity,
            "source_ids": list(c.source_ids),
            "origin": c.origin,
        }
        for i, c in enumerate(claims)
    ]


def log_draft_start(path: Path, run_id: str, evidence: Sequence[EvidenceItem]) -> None:
    """첫 초안을 쓰기 전에 LLM이 쓸 수 있는 근거 전부를 남긴다."""
    rows = [
        {
            "id": e.id,
            "source_type": e.source_type,
            "ingredient": e.ingredient,
            "text": e.text,
            "source_ref": e.source_ref,
            "confidence": e.confidence,
        }
        for e in evidence
    ]
    _write(path, {"run_id": run_id, "event": "draft_start", "evidence": rows})


def log_verify_round(
    path: Path,
    run_id: str,
    *,
    attempt: int,
    llm_check_ran: bool,
    will_retry: bool,
    issues: Sequence[Issue],
    claims: Sequence[Claim],
    judged: Sequence[int] = (),
    verdicts: Mapping[int, Verdict] | None = None,
) -> None:
    """검증 한 번의 결과. 문제가 없어도 남긴다(몇 번째 시도에서 통과했는지 알 수 있다).

    `judged`는 judge에게 보낸 문장 번호, `verdicts`는 그 판정이다. 판정이 빠진 문장은 `supported: null`이다.
    """
    verdicts = verdicts or {}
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
            "claims": _claim_rows(claims),
            "judged_indices": list(judged),
            "verdicts": [
                {
                    "index": i,
                    "supported": verdicts[i].supported if i in verdicts else None,
                    "reason": verdicts[i].reason if i in verdicts else None,
                }
                for i in judged
            ],
        },
    )


def log_finalize(
    path: Path,
    run_id: str,
    *,
    kept: int,
    fixed: int,
    notes: Sequence[str],
    final_claims: Sequence[Claim] = (),
) -> None:
    """최종 리포트에 무엇이 남았는가: 남은 문장 전부, LLM·고정 문장 수, 제외·보충 기록."""
    _write(
        path,
        {
            "run_id": run_id,
            "event": "finalize",
            "llm_claims": kept,
            "fixed_claims": fixed,
            "notes": list(notes),
            "final_claims": _claim_rows(final_claims),
        },
    )
