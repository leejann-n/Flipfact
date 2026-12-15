# ruff: noqa: E501  (한국어 설명 줄 길이)
"""합성 스트레스 테스트셋 생성 (ADR-008).

마스터 성분명을 규칙으로 변형해 (변형된 문자열, 정답 성분 id)를 만든다. 사람이 라벨링하지 않는다.
**실제 평가셋(`normalize_labels.csv`)과 완전히 분리**하고, 보고서에도 "합성 스트레스 테스트"로 따로 낸다.

- dev용과 test용은 **시드와 원본 성분 집합**이 모두 다르다. (성분 id 해시로 나눠 겹치지 않는다)
- test용은 임계값 튜닝에 쓰지 않는다. 튜닝은 dev용으로만 한다.
- 변형 규칙은 매처의 정규화 규칙과 **코드를 공유하지 않는다**. (매처가 자기 규칙으로 만든 문제를 풀면 점수가 부풀려진다)
- 변형 결과가 **다른 성분의 정확한 이름·별칭·INCI와 같아지면 버린다**. (정답이 둘이 되는 문제를 내지 않는다)
"""

import csv
import hashlib
import random
import sqlite3
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from flipfact.config import (
    DB_PATH,
    STRESS_DEV_BASE_FRACTION,
    STRESS_DEV_SEED,
    STRESS_MIN_KEY_LENGTH,
    STRESS_PER_TYPE,
    STRESS_TEST_SEED,
)
from flipfact.eval.normalize_candidates import MasterIndex, make_key, split_inci

CONTROL = "control"  # 변형 없음: 표준명 그대로. 매처가 정상인지 보는 대조군
CASE = "case"
SPACING = "spacing"
HYPHEN = "hyphen"
LEGACY_SPELLING = "legacy_spelling"
ENGLISH_INCI = "english_inci"
TYPO_KO = "typo_ko"
TYPO_EN = "typo_en"
COMBINED = "combined"  # 한글 오탈자 + 띄어쓰기
WORD_ORDER = (
    "word_order"  # 영문 INCI 단어 순서 뒤섞기 (글자 단위 비교는 약하고 의미 비교는 강한 유형)
)
UNRELATED = "unrelated"  # 마스터에 없는 성분처럼 생긴 가짜 이름. 정답은 "매칭 없음"(ingredient_id가 빈 문자열)
PERTURBATION_TYPES = (
    CONTROL,
    CASE,
    SPACING,
    HYPHEN,
    LEGACY_SPELLING,
    ENGLISH_INCI,
    TYPO_KO,
    TYPO_EN,
    COMBINED,
    WORD_ORDER,
    UNRELATED,
)

# 한국 화장품 성분명에서 실제로 섞여 쓰이는 표기 차이 (구명칭·관용 표기 ↔ 현행 표기). 양방향으로 쓴다.
LEGACY_PAIRS: tuple[tuple[str, str], ...] = (
    ("에칠", "에틸"),
    ("메칠", "메틸"),
    ("프로필", "프로필"),  # 자리 표시: 같은 쌍은 건너뛴다
    ("다이", "디"),
    ("트라이", "트리"),
    ("아이소", "이소"),
    ("하이드록시", "히드록시"),
    ("하이드로", "히드로"),
    ("나이아신", "니아신"),
    ("소듐", "나트륨"),
    ("포타슘", "칼륨"),
    ("알코올", "알콜"),
    ("에스터", "에스테르"),
    ("아마이드", "아미드"),
    ("옥사이드", "옥시드"),
    ("카복시", "카르복시"),
)

# 받침 없는 한글 모음 혼동 (듣고 적을 때 자주 틀리는 쌍)
VOWEL_CONFUSIONS = {"ㅔ": "ㅐ", "ㅐ": "ㅔ", "ㅓ": "ㅗ", "ㅗ": "ㅓ", "ㅜ": "ㅡ", "ㅡ": "ㅜ"}
_MEDIALS = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_LATIN_NEIGHBORS = {
    "a": "sq", "e": "wr", "i": "uo", "o": "ip", "u": "yi", "n": "bm", "m": "nk", "l": "k", "t": "ry", "s": "ad", "r": "et", "c": "xv",
}  # fmt: skip


class StressCase(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    split: str  # dev | test
    perturbation: str
    text: str  # 변형된 입력
    ingredient_id: str  # 정답 (변형 전 성분). unrelated는 빈 문자열 = 매칭 없음이 정답
    base_text: str  # 변형 전 문자열 (사람이 점검할 때 쓴다)


class Ingredient(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    name_ko: str
    inci: tuple[str, ...]


def load_ingredients(db_path: Path = DB_PATH) -> list[Ingredient]:
    conn = sqlite3.connect(db_path)
    rows = conn.execute("select id, name_ko, name_inci from ingredients order by id").fetchall()
    conn.close()
    return [Ingredient(id=i, name_ko=n, inci=tuple(split_inci(inci))) for i, n, inci in rows]


def base_split_of(ingredient_id: str) -> str:
    """원본 성분을 dev/test로 나눈다. id 해시로 고정하므로 시드나 순서에 상관없이 같다."""
    bucket = int(hashlib.sha256(ingredient_id.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "dev" if bucket < STRESS_DEV_BASE_FRACTION else "test"


# ---- 변형 함수: 적용할 수 없으면 None ----------------------------------------


def _syllable_vowel_swap(char: str) -> str | None:
    code = ord(char) - 0xAC00
    if not 0 <= code < 11172:
        return None
    medial = (code % 588) // 28
    swapped = VOWEL_CONFUSIONS.get(_MEDIALS[medial])
    if swapped is None:
        return None
    new_medial = _MEDIALS.index(swapped)
    return chr(0xAC00 + (code - medial * 28) + new_medial * 28)


def typo_ko(name: str, rng: random.Random) -> str | None:
    """한글 오탈자: 모음 혼동, 한 글자 빠짐, 글자 중복, 인접 글자 바뀜 중 하나."""
    positions = [i for i, c in enumerate(name) if "가" <= c <= "힣"]
    if len(positions) < 4:
        return None
    ops = ["vowel", "drop", "dup", "swap"]
    rng.shuffle(ops)
    for op in ops:
        i = rng.choice(positions[1:-1] if len(positions) > 3 else positions)
        if op == "vowel":
            new = _syllable_vowel_swap(name[i])
            if new:
                return name[:i] + new + name[i + 1 :]
        elif op == "drop":
            return name[:i] + name[i + 1 :]
        elif op == "dup":
            return name[: i + 1] + name[i:]
        elif op == "swap" and i + 1 < len(name) and name[i] != name[i + 1]:
            return name[:i] + name[i + 1] + name[i] + name[i + 2 :]
    return None


def word_order(text: str, rng: random.Random) -> str | None:
    """영문 단어(3개 이상)를 뒤섞는다. 원래 순서와 같게 나오면 다시 섞고, 안 되면 None."""
    words = text.split()
    if len(words) < 3:
        return None
    for _ in range(5):
        shuffled = words[:]
        rng.shuffle(shuffled)
        if shuffled != words and make_key("".join(shuffled)) != make_key("".join(words)):
            return " ".join(shuffled)
    return None


def typo_en(text: str, rng: random.Random) -> str | None:
    """영문 오탈자: 한 글자 빠짐, 중복, 인접 글자 바뀜, 키보드 이웃 글자로 바뀜."""
    positions = [i for i, c in enumerate(text) if c.isalpha() and c.isascii()]
    if len(positions) < 5:
        return None
    ops = ["drop", "dup", "swap", "neighbor"]
    rng.shuffle(ops)
    for op in ops:
        i = rng.choice(positions[1:-1])
        if op == "drop":
            return text[:i] + text[i + 1 :]
        if op == "dup":
            return text[: i + 1] + text[i:]
        if op == "swap" and i + 1 < len(text) and text[i].lower() != text[i + 1].lower():
            return text[:i] + text[i + 1] + text[i] + text[i + 2 :]
        if op == "neighbor" and text[i].lower() in _LATIN_NEIGHBORS:
            return text[:i] + rng.choice(_LATIN_NEIGHBORS[text[i].lower()]) + text[i + 1 :]
    return None


def legacy_spelling(name: str, rng: random.Random) -> str | None:
    options = []
    for old, new in LEGACY_PAIRS:
        if old == new:
            continue
        if old in name:
            options.append(name.replace(old, new, 1))
        if new in name:
            options.append(name.replace(new, old, 1))
    return rng.choice(options) if options else None


def spacing(name: str, rng: random.Random) -> str | None:
    """띄어쓰기: 있는 공백은 모두 없애고, 공백이 없으면 안쪽 한 곳에 공백을 넣는다."""
    if " " in name:
        return name.replace(" ", "")
    if len(name) < 4:
        return None
    i = rng.randrange(2, len(name) - 1)
    return name[:i] + " " + name[i:]


def hyphen(text: str, rng: random.Random) -> str | None:
    if "-" not in text:
        return None
    return text.replace("-", rng.choice([" ", "", "‐", "–"]))


def case_change(text: str, rng: random.Random) -> str | None:
    if not any(c.isalpha() and c.isascii() for c in text):
        return None
    changed = rng.choice([text.upper(), text.lower(), text.swapcase()])
    return changed if changed != text else None


# ---- 유형별 입력 만들기 ------------------------------------------------------


def _first_inci(ingredient: Ingredient) -> str | None:
    return ingredient.inci[0] if ingredient.inci else None


def make_input(
    perturbation: str, ingredient: Ingredient, rng: random.Random
) -> tuple[str, str] | None:
    """(변형된 입력, 변형 전 문자열). 이 성분에 적용할 수 없으면 None."""
    name, inci = ingredient.name_ko, _first_inci(ingredient)
    builders: dict[str, Callable[[], tuple[str, str | None]]] = {
        CONTROL: lambda: (name, name),
        CASE: lambda: (case_change(inci, rng) if inci else None, inci),  # type: ignore[return-value]
        SPACING: lambda: (spacing(name, rng), name),
        HYPHEN: lambda: _hyphen_input(name, inci, rng),
        LEGACY_SPELLING: lambda: (legacy_spelling(name, rng), name),  # type: ignore[return-value]
        ENGLISH_INCI: lambda: (inci, inci),  # type: ignore[return-value]
        TYPO_KO: lambda: (typo_ko(name, rng), name),  # type: ignore[return-value]
        TYPO_EN: lambda: (typo_en(inci, rng) if inci else None, inci),  # type: ignore[return-value]
        COMBINED: lambda: (_combined(name, rng), name),  # type: ignore[return-value]
        WORD_ORDER: lambda: (word_order(inci, rng) if inci else None, inci),  # type: ignore[return-value]
    }
    text, base = builders[perturbation]()
    if text is None or base is None:
        return None
    return text, base


def _hyphen_input(name: str, inci: str | None, rng: random.Random) -> tuple[str | None, str | None]:
    """하이픈이 있는 쪽(한글 표준명 우선, 없으면 영문 INCI)의 하이픈을 바꾼다."""
    if "-" in name:
        return hyphen(name, rng), name
    if inci and "-" in inci:
        return hyphen(inci, rng), inci
    return None, None


def _combined(name: str, rng: random.Random) -> str | None:
    typo = typo_ko(name, rng)
    return spacing(typo, rng) if typo else None


# ---- 생성 --------------------------------------------------------------------


def make_unrelated(pool: list[Ingredient], rng: random.Random) -> str:
    """마스터에 없는 성분처럼 생긴 가짜 이름. 마스터 이름 조각(한글) 또는 INCI 글자 분포(영문)로 만든다.

    마스터가 4만 6천 개 키로 빽빽해서, 아무 문자열이나 어떤 키와 꽤 비슷하게 나온다. 퍼지 임계값이
    "엉뚱한 것을 맞다고 하는" 정도를 보려면 이런 음성 예시가 필요하다.
    """
    if rng.random() < 0.5:
        chunks = []
        for _ in range(rng.randint(3, 5)):
            name = rng.choice(pool).name_ko
            hangul = [c for c in name if "가" <= c <= "힣"]
            size = rng.randint(2, 3)
            start = rng.randrange(max(1, len(hangul) - size + 1))
            chunks.append("".join(hangul[start : start + size]))
        return "".join(chunks)
    letters = "".join(
        c
        for ing in rng.sample(pool, min(50, len(pool)))
        for inci in ing.inci[:1]
        for c in inci.lower()
        if c.isalpha() and c.isascii()
    )
    words = [
        "".join(rng.choice(letters) for _ in range(rng.randint(4, 9)))
        for _ in range(rng.randint(2, 3))
    ]
    return " ".join(words).title()


def _collides_with_other(text: str, ingredient_id: str, index: MasterIndex) -> bool:
    """변형 결과가 다른 성분의 이름·별칭·INCI와 정확히 같으면 정답이 둘이 되므로 버린다."""
    return any(other != ingredient_id for other, _via in index.exact.get(make_key(text), []))


def generate(
    split: str, db_path: Path = DB_PATH, per_type: int = STRESS_PER_TYPE
) -> list[StressCase]:
    seed = STRESS_DEV_SEED if split == "dev" else STRESS_TEST_SEED
    index = MasterIndex(db_path)
    pool = [
        ing
        for ing in load_ingredients(db_path)
        if base_split_of(ing.id) == split and len(make_key(ing.name_ko)) >= STRESS_MIN_KEY_LENGTH
    ]
    cases: list[StressCase] = []
    for perturbation in PERTURBATION_TYPES:
        rng = random.Random(f"{seed}:{perturbation}")  # 유형마다 독립된 난수열
        if perturbation == UNRELATED:
            cases += _unrelated_cases(split, pool, index, rng, per_type)
            continue
        order = pool[:]
        rng.shuffle(order)
        made = 0
        for ingredient in order:
            if made >= per_type:
                break
            built = make_input(perturbation, ingredient, rng)
            if built is None:
                continue
            text, base = built
            if (
                perturbation != CONTROL
                and make_key(text) == make_key(base)
                and perturbation in (TYPO_KO, TYPO_EN, LEGACY_SPELLING, COMBINED, WORD_ORDER)
            ):
                continue  # 변형이 키를 바꾸지 못했다 (오탈자가 아니다)
            if _collides_with_other(text, ingredient.id, index):
                continue
            made += 1
            cases.append(
                StressCase(
                    case_id=f"{split}-{perturbation}-{made:03d}",
                    split=split,
                    perturbation=perturbation,
                    text=text,
                    ingredient_id=ingredient.id,
                    base_text=base,
                )
            )
    return cases


def _unrelated_cases(
    split: str, pool: list[Ingredient], index: MasterIndex, rng: random.Random, per_type: int
) -> list[StressCase]:
    cases: list[StressCase] = []
    while len(cases) < per_type:
        text = make_unrelated(pool, rng)
        if _collides_with_other(text, "", index):
            continue
        cases.append(
            StressCase(
                case_id=f"{split}-{UNRELATED}-{len(cases) + 1:03d}",
                split=split,
                perturbation=UNRELATED,
                text=text,
                ingredient_id="",
                base_text="",
            )
        )
    return cases


FIELDS = ["case_id", "split", "perturbation", "text", "ingredient_id", "base_text"]


def write_cases(path: Path, cases: list[StressCase]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for case in cases:
            writer.writerow(case.model_dump())


def read_cases(path: Path) -> list[StressCase]:
    with path.open(encoding="utf-8", newline="") as f:
        return [StressCase(**row) for row in csv.DictReader(f)]


def cases_path(directory: Path, split: str) -> Path:
    return directory / f"stress_{split}.csv"
