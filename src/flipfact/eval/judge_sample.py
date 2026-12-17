# ruff: noqa: E501  (한국어 설명 줄 길이)
"""사람 채점 표본과 judge 신뢰도 계산 (ADR-023). LLM을 쓰지 않는다.

- 대기열: 시드를 고정해 섞은 (문장, 근거) 쌍. 한 케이스에서 최대 3문장. judge 출력은 쓰지 않는다.
- 채점 순서: 대기열 순서대로, 층별 유효 라벨(맞음·틀림) 수가 할당량에 못 미친 층의 문장만 낸다.
  "판단 불가"는 할당량에 세지 않는다. 1단계 30건(12:9:9), 2단계는 누적 50건(20:15:15).
- 한 층이 모자라면 다른 층으로 메우지 않고 모자란 채로 보고한다.
- 신뢰도는 그 단계의 채점이 끝났을 때만 계산한다(중간에 엿보지 않는다). judge가 판정을 빠뜨리면 에이전트의
  LLM 검사와 같이 "틀림"으로 센다.
"""

import csv
import random
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from flipfact import config
from flipfact.eval.agreement import (
    bootstrap_interval,
    cluster_bootstrap_interval,
    cohen_kappa,
    decide_judge_status,
    gwet_ac1,
)
from flipfact.eval.judge import JudgePair
from flipfact.eval.metrics import wilson_interval

LabelValue = Literal["yes", "no", "unsure"]
LABEL_FIELDS = ["pair_id", "label", "note", "time"]


class Label(BaseModel):
    pair_id: str
    label: LabelValue
    note: str = ""


def build_queue(pairs: Sequence[JudgePair], *, seed: int = config.JUDGE_SEED) -> list[JudgePair]:
    shuffled = list(pairs)
    random.Random(seed).shuffle(shuffled)
    per_case: Counter[str] = Counter()
    queue = []
    for pair in shuffled:
        if per_case[pair.case_id] < config.JUDGE_MAX_CLAIMS_PER_CASE:
            per_case[pair.case_id] += 1
            queue.append(pair)
    return queue


def quotas(stage: int) -> dict[str, int]:
    """그 단계까지의 누적 층별 유효 라벨 수."""
    if stage not in (1, 2):
        raise ValueError(f"단계는 1 또는 2다: {stage}")
    out = dict(config.JUDGE_STRATA_STAGE_1)
    if stage == 2:
        out = {k: v + config.JUDGE_STRATA_STAGE_2[k] for k, v in out.items()}
    return out


def valid_counts(queue: Sequence[JudgePair], labels: Sequence[Label]) -> dict[str, int]:
    stratum = {p.pair_id: p.stratum for p in queue}
    return dict(Counter(stratum[x.pair_id] for x in labels if x.label != "unsure"))


def next_item(
    queue: Sequence[JudgePair], labels: Sequence[Label], *, stage: int
) -> JudgePair | None:
    """다음에 채점할 문장. 이 단계에서 더 물을 것이 없으면 None."""
    done = {x.pair_id for x in labels}
    counts = valid_counts(queue, labels)
    limit = quotas(stage)
    for pair in queue:
        if pair.pair_id not in done and counts.get(pair.stratum, 0) < limit[pair.stratum]:
            return pair
    return None


def stage_complete(queue: Sequence[JudgePair], labels: Sequence[Label], *, stage: int) -> bool:
    return valid_counts(queue, labels) == quotas(stage)


def read_labels(path: Path) -> list[Label]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return [
            Label(pair_id=r["pair_id"], label=r["label"], note=r["note"])
            for r in csv.DictReader(handle)
        ]  # type: ignore[arg-type]


def record_label(
    path: Path, pair_id: str, label: str, *, note: str = "", replace: bool = False
) -> None:
    """라벨 하나를 덧붙인다. 이미 있는 항목은 `replace` 없이는 바꾸지 않는다."""
    if label not in ("yes", "no", "unsure"):
        raise ValueError(f"라벨은 yes, no, unsure 중 하나다: {label}")
    rows: list[dict[str, str]] = []
    if path.exists():
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
    if any(r["pair_id"] == pair_id for r in rows):
        if not replace:
            raise ValueError(f"이미 채점한 항목이다: {pair_id} (바꾸려면 replace)")
        rows = [r for r in rows if r["pair_id"] != pair_id]
    rows.append(
        {
            "pair_id": pair_id,
            "label": label,
            "note": note,
            "time": datetime.now().isoformat(timespec="seconds"),
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=LABEL_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _agreement(human: Sequence[bool], judge: Sequence[bool]) -> dict[str, object]:
    hit = sum(a == b for a, b in zip(human, judge, strict=True))
    low, high = wilson_interval(hit, len(human))
    return {"hit": hit, "total": len(human), "wilson": [low, high]}


def current_stage(queue: Sequence[JudgePair], labels: Sequence[Label]) -> int:
    """지금 채점이 몇 단계인가. 1단계 할당을 넘겨 채점한 층이 있으면 2단계다.

    총 건수로는 판별하지 않는다. 층이 모자라면 2단계까지 채점해도 30건 이하일 수 있다.
    """
    first = quotas(1)
    return 2 if any(n > first[s] for s, n in valid_counts(queue, labels).items()) else 1


def reliability_report(
    queue: Sequence[JudgePair], labels: Sequence[Label], verdicts: Mapping[str, bool | None]
) -> dict[str, object]:
    valid = [x for x in labels if x.label != "unsure"]
    stage = current_stage(queue, labels)
    if next_item(queue, labels, stage=stage) is not None:
        raise ValueError(
            f"{stage}단계 채점이 끝나지 않았다(30건 또는 50건이 차야 계산한다): 현재 유효 {len(valid)}건"
        )
    by_id = {p.pair_id: p for p in queue}
    human = [x.label == "yes" for x in valid]
    judge = [verdicts.get(x.pair_id) is True for x in valid]
    cases = [by_id[x.pair_id].case_id for x in valid]
    kappa = cohen_kappa(human, judge)
    interval = bootstrap_interval(human, judge, cohen_kappa)
    clustered = cluster_bootstrap_interval(human, judge, cases, cohen_kappa)
    status = decide_judge_status(kappa, interval, stage=stage)
    if status == "extend" and next_item(queue, labels, stage=2) is None:
        status = "reference"  # 2단계에서 더 채점할 문장이 없다(ADR-023: 못 채우면 참고용)
    strata = {}
    for stratum in sorted({by_id[x.pair_id].stratum for x in valid}):
        index = [i for i, x in enumerate(valid) if by_id[x.pair_id].stratum == stratum]
        strata[stratum] = _agreement([human[i] for i in index], [judge[i] for i in index])
    return {
        "n": len(valid),
        "stage": stage,
        "human_yes": sum(human),
        "judge_yes": sum(judge),
        "agreement": _agreement(human, judge),
        "kappa": kappa,
        "kappa_interval": {
            "low": interval.low,
            "high": interval.high,
            "undefined_resamples": interval.undefined,
        },
        "kappa_interval_by_case": {"low": clustered.low, "high": clustered.high},
        "gwet_ac1": gwet_ac1(human, judge),
        "agreement_by_stratum": strata,
        "unsure": len(labels) - len(valid),
        "missing_verdicts": sum(verdicts.get(x.pair_id) is None for x in valid),
        "status": status,
    }
