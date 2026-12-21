"""예시 내용의 sha256. 파일은 자기 해시를 담을 수 없어서 **입력과 리포트 본문만** 해시한다.

- 정렬한 JSON(키 순서·들여쓰기·줄바꿈과 무관)을 해시하므로 OS별 줄바꿈 차이에 흔들리지 않는다.
- 생성 조건(`generation`)은 해시에 넣지 않는다(해시 값 자신이 거기 들어 있다). 그래서 이 해시는
  "무엇을 넣어 무엇이 나왔나"가 바뀌었는지만 잡고, 생성 조건 칸의 수정은 잡지 못한다.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from flipfact.agent.models import AnalysisReport
from flipfact.demo.models import DemoExample, DemoRequest


def content_digest(request: DemoRequest, report: AnalysisReport) -> str:
    canonical = json.dumps(
        {"request": request.model_dump(mode="json"), "report": report.model_dump(mode="json")},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def content_matches(example: DemoExample) -> bool:
    return content_digest(example.request, example.report) == example.generation.content_sha256


def backfill_content_hash(data: dict[str, Any], *, today: date) -> dict[str, Any]:
    """해시 칸이 없는 예전 파일에 해시를 채운다. **생성 직후가 아니라 지금 파일의 해시**라서
    `hash_basis`에 그 사실을 남긴다(이 시점 이후의 변경만 잡는다)."""
    generation = data["generation"]
    if "content_sha256" in generation:
        raise ValueError("이미 해시가 있는 파일이다. 생성 시점 해시를 덮어쓰지 않는다.")
    request = DemoRequest.model_validate(data["request"])
    report = AnalysisReport.model_validate(data["report"])
    return {
        **data,
        "generation": {
            **generation,
            "content_sha256": content_digest(request, report),
            "hash_basis": f"backfilled {today.isoformat()}",
        },
    }
