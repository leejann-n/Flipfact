"""별표 파싱 정확도 지표. (ADR-007, EVAL_PLAN regulation_parse)

전체 추정 = (불일치 항목 중 HWPX 파서가 맞은 수 + Σ 층별 일치 항목 수 × 층별 표본 정확도) / 전체.
층별 표본 정확도의 Wilson 95% 하한으로 같은 식을 계산한 값은 "보수적 하한"이다.
이 하한은 층마다 따로 95%인 구간을 합친 것이라 전체에 대한 95% 구간이 아니다.
"""

from dataclasses import dataclass

from flipfact.eval.metrics import wilson_interval


@dataclass(frozen=True)
class Stratum:
    name: str
    population: int  # 층의 항목 수
    sampled: int  # 사람(또는 LLM)이 확인한 표본 수
    correct: int  # 그중 HWPX 파서가 맞은 수

    @property
    def accuracy(self) -> float:
        return self.correct / self.sampled

    @property
    def wilson(self) -> tuple[float, float]:
        return wilson_interval(self.correct, self.sampled)


@dataclass(frozen=True)
class WeightedAccuracy:
    total: int
    point: float
    conservative_lower: float


def weighted_accuracy(
    disagreement_total: int, disagreement_correct: int, strata: list[Stratum]
) -> WeightedAccuracy:
    """불일치 항목은 전수 확인, 일치 항목은 층별 표본으로 추정한다."""
    if not 0 <= disagreement_correct <= disagreement_total:
        raise ValueError("불일치 항목의 정답 수가 범위를 벗어났다")
    for s in strata:
        if not 0 < s.sampled <= s.population or not 0 <= s.correct <= s.sampled:
            raise ValueError(f"{s.name}: 표본 수가 올바르지 않다")
    total = disagreement_total + sum(s.population for s in strata)
    point = disagreement_correct + sum(s.population * s.accuracy for s in strata)
    lower = disagreement_correct + sum(s.population * s.wilson[0] for s in strata)
    return WeightedAccuracy(total=total, point=point / total, conservative_lower=lower / total)
