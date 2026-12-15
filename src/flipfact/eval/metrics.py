"""평가 지표 계산 (순수 함수)."""

import math

Z_95 = 1.959964  # 정규분포의 97.5% 지점


def wilson_interval(successes: int, total: int, z: float = Z_95) -> tuple[float, float]:
    """이항 비율의 Wilson 신뢰구간 (기본 95%). 표본이 작아도 0~1 안에 있다."""
    if total <= 0:
        raise ValueError("표본 크기는 1 이상이어야 한다")
    if not 0 <= successes <= total:
        raise ValueError(f"성공 수({successes})가 0~{total} 밖이다")
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, center - margin), min(1.0, center + margin)
