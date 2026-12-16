"""rules 평가셋 (a): 별표 원문에서 무작위로 뽑은 항목 (ADR-014).

정답은 별표에서 구성상 정해진다(그 항목의 이름·CAS가 입력이고 그 항목이 정답). **사람이 확인하지
않았고 독립 검증이 아니다.** 파싱이 맞다는 전제에서 "이름·CAS를 조회하는 경로"의 재현율만 잰다.
추출은 시드를 고정하고 별표 1·2를 따로 뽑아, 한쪽 풀이 바뀌어도 다른 쪽 표본이 바뀌지 않게 한다.
"""

import json
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from flipfact.config import (
    NORMALIZE_EVAL_DIR,
    RULES_ANNEX_CASES_FILE,
    RULES_ANNEX_CASES_PER_ANNEX,
    RULES_EVAL_SEED,
    RULES_TEST_FRACTION,
)
from flipfact.regulation.index import RuleRecord

Split = Literal["dev", "test"]


class AnnexCase(BaseModel):
    """별표 항목 하나. `name`과 `cas`가 입력이고 `rule_id`가 정답이다."""

    case_id: str
    split: Split
    rule_id: str
    annex: int
    category: str
    name: str
    cas: list[str]


def sample_annex_cases(
    rules: Sequence[RuleRecord],
    *,
    seed: int = RULES_EVAL_SEED,
    per_annex: int = RULES_ANNEX_CASES_PER_ANNEX,
    test_fraction: float = RULES_TEST_FRACTION,
) -> list[AnnexCase]:
    """별표마다 `per_annex`건을 무작위로 뽑고 dev/test로 나눈다. 같은 입력이면 같은 결과다."""
    cases: list[AnnexCase] = []
    for annex in (1, 2):
        pool = sorted((r for r in rules if r.annex == annex), key=lambda r: r.id)
        if len(pool) < per_annex:
            raise ValueError(f"별표 {annex} 항목이 {per_annex}건보다 적다: {len(pool)}")
        picked = random.Random(f"{seed}:{annex}").sample(pool, per_annex)
        test_count = round(per_annex * test_fraction)
        for position, rule in enumerate(picked):
            split: Split = "test" if position < test_count else "dev"
            cases.append(
                AnnexCase(
                    case_id=f"{rule.id}-annex",
                    split=split,
                    rule_id=rule.id,
                    annex=rule.annex,
                    category=rule.category,
                    name=rule.name,
                    cas=list(rule.cas),
                )
            )
    return sorted(cases, key=lambda c: (c.split, c.case_id))


def write_annex_cases(cases: Sequence[AnnexCase], base_dir: Path = NORMALIZE_EVAL_DIR) -> None:
    for split in ("dev", "test"):
        path = base_dir / split / RULES_ANNEX_CASES_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [c.model_dump_json() for c in cases if c.split == split]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def load_annex_cases(split: Split, base_dir: Path = NORMALIZE_EVAL_DIR) -> list[AnnexCase]:
    """한 분할만 읽는다. 분할을 반드시 지정해야 하므로 dev와 test가 실수로 섞이지 않는다."""
    path = base_dir / split / RULES_ANNEX_CASES_FILE
    cases = [
        AnnexCase.model_validate(json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    wrong = [c.case_id for c in cases if c.split != split]
    if wrong:
        raise ValueError(f"{path}에 다른 분할의 케이스가 섞여 있다: {wrong[:3]}")
    return cases
