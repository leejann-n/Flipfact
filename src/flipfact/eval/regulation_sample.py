"""별표 파싱 정확도(regulation_parse) 대조용 표본 추출.

- 별표 1: 전체 항목에서 단순 무작위로 N건
- 별표 2: 분류(보존제, 자외선 차단, 염모제, 기타)별 항목 수에 비례해 N건을 층화 추출
  (비례 배분은 최대잉여법: 내림한 값의 합이 모자라면 소수점 부분이 큰 분류부터 1건씩 더한다)

같은 시드와 같은 입력이면 항상 같은 표본이 나온다. 추출은 항목 id만 보고 하므로,
파싱 결과의 내용(오류가 있어 보이는 항목 등)이 표본 선택에 영향을 주지 않는다.
"""

import random
from collections.abc import Mapping, Sequence


def allocate_proportionally(sizes: Mapping[str, int], total: int) -> dict[str, int]:
    """분류별 크기에 비례해 `total`건을 정수로 배분한다. 소수점 부분이 같으면 앞선 분류 먼저."""
    population = sum(sizes.values())
    if population < total:
        raise ValueError(f"모집단({population})이 표본 크기({total})보다 작다")
    exact = {k: total * v / population for k, v in sizes.items()}
    allocation = {k: int(x) for k, x in exact.items()}
    order = sorted(sizes, key=lambda k: (-(exact[k] - allocation[k]), list(sizes).index(k)))
    for key in order[: total - sum(allocation.values())]:
        allocation[key] += 1
    return allocation


def draw_regulation_parse_sample(
    annex1_ids: Sequence[str],
    annex2_ids_by_category: Mapping[str, Sequence[str]],
    *,
    seed: int,
    annex1_size: int,
    annex2_size: int,
) -> dict[str, list[str]]:
    """층(별표 1, 별표 2의 각 분류)별로 id를 뽑는다. 결과는 층 안에서 id 순으로 정렬한다."""
    if annex1_size > len(annex1_ids):
        raise ValueError("별표 1 표본 크기가 항목 수보다 크다")
    rng = random.Random(seed)
    sample: dict[str, list[str]] = {"별표 1": sorted(rng.sample(sorted(annex1_ids), annex1_size))}
    sizes = {c: len(ids) for c, ids in annex2_ids_by_category.items()}
    for category, count in allocate_proportionally(sizes, annex2_size).items():
        pool = sorted(annex2_ids_by_category[category])
        sample[f"별표 2 {category}"] = sorted(rng.sample(pool, count))
    return sample


BOUNDARY_STRATUM = "경계 규칙 검증"


def _draw(pool: Sequence[str], size: int, seed: int, stratum: str) -> list[str]:
    """층마다 따로 시드를 만들어, 다른 층의 풀이 바뀌어도 이 층의 표본은 바뀌지 않게 한다."""
    if size > len(pool):
        raise ValueError(f"{stratum}: 표본 크기({size})가 풀({len(pool)})보다 크다")
    return sorted(random.Random(f"{seed}:{stratum}").sample(sorted(pool), size))


def draw_review_sample(
    agreed_by_annex: Mapping[int, Sequence[str]],
    boundary_merged: Sequence[str],
    *,
    seed: int,
    per_annex: int,
    boundary_size: int,
) -> dict[str, list[str]]:
    """이중 대조에서 사람이 확인할 일치 항목 표본 (ADR-007).

    - `agreed_by_annex`: 별표별로 두 추출기가 일치한 항목 id (쪽 경계 규칙으로 일치된 것은 뺀다)
    - `boundary_merged`: 쪽 경계 규칙으로 일치 처리된 항목 id. 규칙이 맞는지 보려고 따로 뽑는다.
    불일치 항목은 전부 사람이 보므로 여기서 뽑지 않는다.
    """
    sample = {
        f"일치 표본 별표 {annex}": _draw(ids, per_annex, seed, f"agreed-{annex}")
        for annex, ids in sorted(agreed_by_annex.items())
    }
    sample[BOUNDARY_STRATUM] = _draw(boundary_merged, boundary_size, seed, "boundary")
    return sample
