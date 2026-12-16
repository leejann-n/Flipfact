# ruff: noqa: E501  (한국어 설명 줄 길이)
"""두 채점자(사람과 judge)의 일치도 통계. 순수 함수이고 LLM·파일을 쓰지 않는다.

왜 kappa인가: 일치율만 보면 정답이 거의 다 "맞음"일 때 아무 판정이나 해도 높게 나온다. Cohen's kappa는
"우연히 맞을 확률"을 빼고 센다. 그런데 정답이 한쪽에 쏠리면 kappa가 낮게 나오는 문제가 있어서
Gwet AC1을 함께 보고한다(판정 기준은 ADR-023대로 kappa다).

왜 부트스트랩인가: 표본이 30~50건이라 kappa 점추정이 얼마나 흔들리는지 공식으로 단정하기 어렵다.
표본에서 같은 크기로 복원 추출을 수천 번 반복해 kappa를 매번 구하고, 가운데 95%를 구간으로 쓴다.
"""

import math
import random
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from flipfact import config

Statistic = Callable[[Sequence[bool], Sequence[bool]], float | None]
JudgeStatus = Literal["indicator", "reference", "extend"]


@dataclass(frozen=True)
class Interval:
    """95% 구간. `undefined`는 통계량을 계산할 수 없어 버린 재표본 수다(한쪽 라벨만 뽑힌 경우)."""

    low: float
    high: float
    undefined: int


def _check(a: Sequence[bool], b: Sequence[bool]) -> None:
    if len(a) != len(b):
        raise ValueError(f"길이가 다르다: {len(a)} != {len(b)}")
    if not a:
        raise ValueError("표본이 비어 있다")


def percent_agreement(a: Sequence[bool], b: Sequence[bool]) -> float:
    _check(a, b)
    return sum(x == y for x, y in zip(a, b, strict=True)) / len(a)


def cohen_kappa(a: Sequence[bool], b: Sequence[bool]) -> float | None:
    """이진 라벨의 Cohen's kappa. 우연 일치 확률이 1(둘 다 한 라벨만 씀)이면 정의되지 않아 None."""
    po = percent_agreement(a, b)
    pa, pb = sum(a) / len(a), sum(b) / len(b)
    pe = pa * pb + (1 - pa) * (1 - pb)
    if math.isclose(pe, 1.0):
        return None
    return (po - pe) / (1 - pe)


def gwet_ac1(a: Sequence[bool], b: Sequence[bool]) -> float:
    """Gwet의 AC1. 한쪽 라벨이 압도적일 때도 kappa처럼 무너지지 않는다."""
    po = percent_agreement(a, b)
    pi = (sum(a) / len(a) + sum(b) / len(b)) / 2
    pe = 2 * pi * (1 - pi)
    return (po - pe) / (1 - pe)


def _interval(values: list[float | None], undefined_floor: int = 0) -> Interval:
    valid = [v for v in values if v is not None]
    undefined = len(values) - len(valid) + undefined_floor
    if not valid:
        return Interval(low=math.nan, high=math.nan, undefined=undefined)
    low, high = np.percentile(valid, [2.5, 97.5])
    return Interval(low=float(low), high=float(high), undefined=undefined)


def bootstrap_interval(
    a: Sequence[bool],
    b: Sequence[bool],
    statistic: Statistic,
    *,
    resamples: int = config.JUDGE_BOOTSTRAP_RESAMPLES,
    seed: int = config.JUDGE_BOOTSTRAP_SEED,
) -> Interval:
    """쌍 단위 복원 추출 부트스트랩의 백분위 95% 구간 (ADR-023의 판정 기준에 쓰는 구간)."""
    _check(a, b)
    rng = random.Random(seed)
    n = len(a)
    values: list[float | None] = []
    for _ in range(resamples):
        idx = [rng.randrange(n) for _ in range(n)]
        values.append(statistic([a[i] for i in idx], [b[i] for i in idx]))
    return _interval(values)


def cluster_bootstrap_interval(
    a: Sequence[bool],
    b: Sequence[bool],
    clusters: Sequence[Hashable],
    statistic: Statistic,
    *,
    resamples: int = config.JUDGE_BOOTSTRAP_RESAMPLES,
    seed: int = config.JUDGE_BOOTSTRAP_SEED,
) -> Interval:
    """케이스(군집) 단위로 뽑는 부트스트랩. 같은 케이스의 문장은 독립이 아니라서 구간이 더 넓어질 수 있다.

    보고용 민감도 분석이다. 판정 기준은 쌍 단위 구간이다(ADR-023).
    """
    _check(a, b)
    if len(clusters) != len(a):
        raise ValueError(f"군집 수가 맞지 않는다: {len(clusters)} != {len(a)}")
    members: dict[Hashable, list[int]] = {}
    for i, key in enumerate(clusters):
        members.setdefault(key, []).append(i)
    keys = list(members)
    rng = random.Random(seed)
    values: list[float | None] = []
    for _ in range(resamples):
        idx = [i for key in (rng.choice(keys) for _ in keys) for i in members[key]]
        values.append(statistic([a[i] for i in idx], [b[i] for i in idx]))
    return _interval(values)


def decide_judge_status(kappa: float | None, interval: Interval, *, stage: int) -> JudgeStatus:
    """ADR-023의 표기 기준과 중단 규칙.

    - indicator: 점추정 ≥ 0.6 이고 구간 하한 ≥ 0.4 → judge 점수를 지표로 쓴다.
    - reference: 상한 < 0.6(명백히 못 미침)이거나 마지막 단계에서도 기준 미달 → 참고용.
    - extend: 1단계에서 애매함(또는 kappa 계산 불가) → 2단계 20건을 더 채점한다.
    2단계(50건)는 마지막이라 extend를 돌려주지 않는다.
    """
    if stage not in (1, 2):
        raise ValueError(f"단계는 1 또는 2다: {stage}")
    if kappa is not None:
        if kappa >= config.JUDGE_KAPPA_MIN and interval.low >= config.JUDGE_KAPPA_LOWER_MIN:
            return "indicator"
        if stage == 1 and interval.high < config.JUDGE_KAPPA_MIN:
            return "reference"
    return "extend" if stage == 1 else "reference"
