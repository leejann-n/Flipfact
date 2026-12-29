"""회수 매칭 평가 사례를 만들고 채점한다. 만드는 규칙은 ADR-049에 코드보다 먼저 적었다."""

import random
import unicodedata
from collections.abc import Sequence
from datetime import date

from pydantic import BaseModel

from flipfact import config
from flipfact.ingest.recalls import RecallRecord
from flipfact.recall.matcher import check_recall, name_key

TEST_SHARE = 0.4
# 형제 이름(어려운 음성)을 만드는 낱말 바꿈. 앞의 것부터 처음 맞는 하나만 바꾼다.
SIBLING_SWAPS = (
    ("샴푸", "린스"),
    ("바디워시", "바디로션"),
    ("립밤", "립틴트"),
    ("립 오일", "립 글로스"),
    ("물티슈", "화장솜"),
    ("핸드클리너", "핸드로션"),
    ("비누", "클렌징폼"),
    ("크림", "로션"),
    ("토닉", "에센스"),
    ("스크럽", "오일"),
    ("브라운", "블랙"),
    ("블랙", "레드"),
    ("베이지", "그린"),
    ("핑크", "옐로우"),
    ("거품입욕제", "바디클렌저"),
)
# 오타: 헷갈리기 쉬운 모음 쌍 (NFD 중성)
_VOWEL_TYPOS = str.maketrans({"ᅢ": "ᅦ", "ᅦ": "ᅢ", "ᅩ": "ᅮ", "ᅮ": "ᅩ", "ᅥ": "ᅩ", "ᅳ": "ᅮ", "ᅵ": "ᅳ"})


class RecallCase(BaseModel):
    split: str  # dev / test
    kind: str  # exact, spacing, typo, volume, company, product, sibling
    query: str
    expected: str = ""  # 양성이면 정답 품목명, 음성이면 빈 문자열
    company: str = ""


class RecallScore(BaseModel):
    positives: int
    misses: int
    negatives: int
    false_alarms: int


def _typo(name: str, rng: random.Random) -> str:
    """음절 하나의 모음을 바꾼다. 바꿀 모음이 없으면 한 글자를 뺀다."""
    swappable = [
        i
        for i, ch in enumerate(name)
        if unicodedata.normalize("NFD", ch).translate(_VOWEL_TYPOS)
        != unicodedata.normalize("NFD", ch)
    ]
    if swappable:
        i = rng.choice(swappable)
        changed = unicodedata.normalize("NFD", name[i]).translate(_VOWEL_TYPOS)
        return name[:i] + unicodedata.normalize("NFC", changed) + name[i + 1 :]
    i = rng.choice([i for i, ch in enumerate(name) if ch.isalnum()])
    return name[:i] + name[i + 1 :]


def _respace(name: str) -> str:
    if " " in name:
        return name.replace(" ", "")
    middle = len(name) // 2
    return f"{name[:middle]} {name[middle:]}"


def _sibling(name: str) -> str | None:
    for old, new in SIBLING_SWAPS:
        if old in name:
            return name.replace(old, new, 1)
    return None


def _split(items: Sequence[str], weights: dict[str, int], rng: random.Random) -> dict[str, str]:
    """항목을 섞어 무게 합의 TEST_SHARE를 넘길 때까지 test로 보낸다."""
    order = sorted(items)
    rng.shuffle(order)
    target = sum(weights[i] for i in order) * TEST_SHARE
    result, taken = {}, 0
    for item in order:
        result[item] = "test" if taken < target else "dev"
        taken += weights[item]
    return result


def build_cases(
    records: Sequence[RecallRecord], products: Sequence[str], *, seed: int
) -> list[RecallCase]:
    rng = random.Random(seed)
    names = {r.item_name: r.company for r in records}  # 같은 이름의 레코드는 한 번만
    recalled = {name_key(n) for n in names}
    counts: dict[str, int] = {}
    for company in names.values():
        counts[company] = counts.get(company, 0) + 1
    company_split = _split(list(counts), counts, rng)

    cases: list[RecallCase] = []
    for name, company in sorted(names.items()):
        common = {"split": company_split[company], "company": company}
        for kind, query in (
            ("exact", name),
            ("spacing", _respace(name)),
            ("typo", _typo(name, rng)),
            ("volume", f"{name} 150ml"),
            ("company", f"{company} {name}"),
        ):
            cases.append(RecallCase(kind=kind, query=query, expected=name, **common))
        sibling = _sibling(name)
        if sibling and name_key(sibling) not in recalled:
            cases.append(RecallCase(kind="sibling", query=sibling, **common))

    unrelated = sorted({p for p in products if name_key(p) and name_key(p) not in recalled})
    product_split = _split(unrelated, dict.fromkeys(unrelated, 1), rng)
    cases += [RecallCase(split=product_split[p], kind="product", query=p) for p in unrelated]
    return cases


def score_cases(
    cases: Sequence[RecallCase], records: Sequence[RecallRecord], *, threshold: float
) -> RecallScore:
    """미탐: 정답 이름이 후보에 없다. 오탐: 없어야 하는 질의에 후보가 나온다."""
    positives = misses = negatives = false_alarms = 0
    for case in cases:
        result = check_recall(
            case.query, records, snapshot="00000000", today=date.min, threshold=threshold
        )
        found = {c.record.item_name for c in result.candidates}
        if case.expected:
            positives += 1
            misses += case.expected not in found
        else:
            negatives += 1
            false_alarms += bool(found)
    return RecallScore(
        positives=positives, misses=misses, negatives=negatives, false_alarms=false_alarms
    )


def select_threshold(scores: dict[float, RecallScore]) -> float:
    """dev에서 임계값을 고른다 (ADR-049): 오탐 목표 안에서 미탐 최소, 동률이면 높은 값."""
    within = [
        t
        for t, s in scores.items()
        if s.false_alarms <= config.RECALL_MAX_FALSE_ALARM_RATE * s.negatives
    ]
    if within:
        return min(within, key=lambda t: (scores[t].misses, -t))
    return min(scores, key=lambda t: (scores[t].false_alarms, scores[t].misses, -t))
