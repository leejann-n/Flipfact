"""예시 스펙·결과 파일 읽기와, 지금 데이터와 기준일이 다른지 비교."""

from __future__ import annotations

import json
from pathlib import Path

from flipfact.demo.models import DemoExample, DemoSpec
from flipfact.service.ingredients import DataInfo


def load_specs(path: Path) -> list[DemoSpec]:
    specs = [DemoSpec.model_validate(item) for item in json.loads(path.read_text(encoding="utf-8"))]
    ids = [s.id for s in specs]
    if len(set(ids)) != len(ids):
        raise ValueError(f"예시 id가 겹친다: {ids}")
    return sorted(specs, key=lambda s: s.order)


def load_examples(folder: Path) -> list[DemoExample]:
    """폴더의 예시 JSON을 `order` 순서로 읽는다. 틀린 파일은 에러로 거부한다(건너뛰지 않는다)."""
    examples = [
        DemoExample.model_validate_json(p.read_text(encoding="utf-8"))
        for p in sorted(folder.glob("*.json"))
    ]
    return sorted(examples, key=lambda e: e.order)


def data_mismatch(example: DemoExample, current: DataInfo | None) -> str | None:
    """예시를 만든 데이터와 지금 데이터의 기준일이 다르면 화면에 띄울 문장을 돌려준다."""
    if current is None:
        return None
    made = example.generation
    if made.data_snapshot == current.snapshot and made.notice_no == current.notice_no:
        return None
    return (
        f"이 예시는 데이터 기준일 {made.data_snapshot}({made.notice_no})로 만들었다. "
        f"지금 데이터는 {current.snapshot}({current.notice_no}) 기준이라 결과가 다를 수 있다."
    )
