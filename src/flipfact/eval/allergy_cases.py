# ruff: noqa: E501  (한국어 설명 줄 길이)
"""알레르기 질의 평가 사례를 만든다 (ADR-044).

사례 하나 = (알레르기 이름 1개, 합성 성분표 1개, 같은 성분이 있는가).
- 정답은 매처가 아니라 **마스터 레코드 동일성**(같은 id 또는 같은 CAS)으로 정한다.
- 오타·띄어쓰기/대소문자/기호 변형은 **새 시드의 스크립트**가 만든다. 정규화 스트레스 생성기(ADR-008)의
  코드와 시드를 쓰지 않는다. 구명칭·영문 별칭은 사람이 직접 쓴 파일(`allergy_handwritten.csv`)에서 온다.
- 이웃 성분(이름이 비슷하지만 다른 성분)은 글자 2-gram Dice로 고른다. 정규화 모듈과 코드를 공유하지 않는다.
- 확신이 낮은 직접 작성 변형과 염 형태·가공 차이가 의심되는 이웃은 사례에 쓰지 않고 `needs_human`으로 모은다.
"""

import csv
import math
import os
import random
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Container
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from flipfact.eval.allergy_master import AllergyMaster, allergy_key
from flipfact.eval.allergy_split import AllergySplit

VariantType = Literal["master_literal", "typo", "spacing", "old_name", "english_alias"]
VariantSource = Literal["script", "handwritten"]

_HANGUL_BASE = 0xAC00
_VOWEL_SWAPS = {  # 비슷하게 헷갈리는 모음(중성 인덱스)
    1: 5,
    5: 1,  # ㅐ↔ㅔ
    4: 8,
    8: 4,  # ㅓ↔ㅗ
    0: 2,
    2: 0,  # ㅏ↔ㅑ
    13: 18,
    18: 13,  # ㅜ↔ㅡ
    20: 19,
    19: 20,  # ㅣ↔ㅢ
}
_KEY_NEIGHBORS = {
    "a": "sq",
    "e": "wr",
    "i": "uo",
    "o": "ip",
    "u": "yi",
    "n": "bm",
    "m": "n",
    "l": "k",
    "t": "ry",
    "r": "et",
    "s": "ad",
    "c": "xv",
    "p": "o",
    "h": "gj",
    "y": "tu",
}
# 염 형태·가공 차이가 의심되는 이웃을 걸러내는 단어 (이웃 후보를 정하는 용도이며 판정이 아니다)
_MODIFIERS_EN = {
    "sodium", "disodium", "trisodium", "tetrasodium", "potassium", "dipotassium",
    "calcium", "magnesium", "zinc", "ammonium", "hydrolyzed", "hydrogenated", "acid", "hcl",
}  # fmt: skip
_MODIFIERS_KO = (
    "다이소듐", "트라이소듐", "테트라소듐", "소듐", "다이포타슘", "포타슘", "칼슘", "마그네슘",
    "징크", "암모늄", "하이드롤라이즈드", "하이드로제네이티드", "애씨드",
)  # fmt: skip
# 부위·가공을 나타내는 낱말. 이것만 다른 이름은 같은 성분의 부위·가공 차이일 수 있어 이웃으로 쓰지 않는다
_PARTS_KO = (
    "발효용해물", "발효물", "추출물", "씨오일", "오일", "버터", "왁스", "수지", "열매", "껍질", "뿌리",
    "줄기", "가루", "즙", "잎", "꽃", "씨", "수", "검",
)  # fmt: skip
SUSPECT_COMMON_PREFIX_KO = (
    5  # 한글 이름이 이만큼 같은 글자로 시작하면 의심(같은 식물·물질의 가공·번호 차이)
)
SUSPECT_PREFIX_NEIGHBOR = 6  # 염·가공 단어를 뺀 영문 이름의 앞 글자가 이만큼 같으면 의심
SUSPECT_PREFIX_FILLER = 4  # 성분표 채움 성분은 더 넓게 거른다 (거르는 비용이 없다)
NEIGHBOR_MIN_DICE = 0.45
NEIGHBOR_TOP_K = 5
NEIGHBOR_SHARE = (
    0.65  # 음성 중 이웃 성분이 성분표에 든 사례의 목표 비율 (ADR은 1/2 이상을 요구한다)
)
LIST_MIN, LIST_MAX = 9, 18
CROSS_RECORD_RATE = 0.15  # 같은 CAS의 다른 레코드 이름을 성분표에 쓰는 비율(그런 레코드가 있을 때)


@dataclass(frozen=True)
class HandwrittenVariant:
    ingredient_id: str
    input: str
    variant_type: Literal["old_name", "english_alias"]
    # high: 작성자가 확신함 / low: 확신 없음(needs_human) / human_confirmed·human_excluded: 사용자가 판단함
    confidence: Literal["high", "low", "human_confirmed", "human_excluded"]
    note: str = ""


@dataclass(frozen=True)
class Quota:
    """ADR-044 결정 5의 최소 건수. `master_max`는 마스터 표기 그대로인 양성의 상한이다."""

    positives: int
    negatives: int
    typo: int
    spacing: int
    old_name: int
    english_alias: int
    master_max: int


class CaseToken(BaseModel):
    text: str
    ingredient_id: str


class AllergyCase(BaseModel):
    id: str
    split: str
    input: str
    input_id: str
    variant_type: VariantType
    variant_source: VariantSource
    expected_present: bool
    tokens: list[CaseToken]
    neighbor_id: str | None = None
    label_rule: Literal["same_id", "same_cas", "none"] = "none"
    list_notation_differs: bool = False

    @property
    def ingredient_text(self) -> str:
        return ", ".join(t.text for t in self.tokens)


class NeedsHuman(BaseModel):
    kind: (
        str  # handwritten_low_confidence | handwritten_collision | neighbor_variant_suspect(감사용)
    )
    ingredient_id: str
    other_id: str = ""
    text: str = ""
    reason: str


@dataclass
class BuildResult:
    cases: list[AllergyCase]
    needs_human: list[NeedsHuman]
    dropped: Counter = field(default_factory=Counter)
    # 염 형태·가공 차이가 의심돼 이웃으로 쓰지 않은 쌍. ADR-044 결정 12의 원칙("제외")을 자동 적용한 것이라 사람 확인 대상이 아니다
    excluded_neighbors: list[NeedsHuman] = field(default_factory=list)


@dataclass
class QuotaReport:
    counts: dict[str, float]
    shortfalls: list[str]


# ---- 변형 생성 ----


def dice(a: str, b: str) -> float:
    """글자 2-gram Dice 계수. rapidfuzz나 정규화 모듈을 쓰지 않는다."""

    def grams(s: str) -> set[str]:
        return {s[i : i + 2] for i in range(len(s) - 1)} or {s}

    ga, gb = grams(a), grams(b)
    return 2 * len(ga & gb) / (len(ga) + len(gb))


def _is_hangul(ch: str) -> bool:
    return 0xAC00 <= ord(ch) <= 0xD7A3


def _typo_once(source: str, rng: random.Random) -> str:
    positions = [
        i for i, ch in enumerate(source) if _is_hangul(ch) or ch.isascii() and ch.isalpha()
    ]
    if len(positions) < 4:
        return source
    i = rng.choice(positions)
    ch = source[i]
    if _is_hangul(ch):
        op = rng.choice(["delete", "swap", "vowel"])
        if op == "vowel":
            code = ord(ch) - _HANGUL_BASE
            vowel = (code // 28) % 21
            if vowel in _VOWEL_SWAPS:
                new = _VOWEL_SWAPS[vowel]
                return source[:i] + chr(ord(ch) + (new - vowel) * 28) + source[i + 1 :]
            op = "delete"
    else:
        op = rng.choice(["delete", "swap", "double", "key"])
        if op == "key":
            near = _KEY_NEIGHBORS.get(ch.lower())
            if near:
                new = rng.choice(near)
                return source[:i] + (new.upper() if ch.isupper() else new) + source[i + 1 :]
            op = "double"
    if op == "delete":
        return source[:i] + source[i + 1 :]
    if op == "double":
        return source[: i + 1] + ch + source[i + 1 :]
    if i + 1 < len(source) and source[i + 1] != ch:  # swap
        return source[:i] + source[i + 1] + ch + source[i + 2 :]
    return source


def make_typo(source: str, rng: random.Random, *, known_keys: Container[str]) -> str | None:
    """한 글자 오타. 다른 마스터 이름과 겹치거나 원래와 같으면 버리고 다시 만든다. 못 만들면 None."""
    base_key = allergy_key(source)
    for _ in range(60):
        typo = _typo_once(source, rng)
        key = allergy_key(typo)
        if typo != source and key != base_key and key not in known_keys:
            return typo
    return None


def make_spacing_variant(
    source: str, rng: random.Random, *, is_master_string: Callable[[str], bool]
) -> str | None:
    """대소문자·띄어쓰기·하이픈만 바꾼 변형. 키(allergy_key)는 같고 글자는 달라야 하며 마스터 글자 그대로이면 안 된다."""
    for _ in range(60):
        text = source
        ops = rng.sample(
            ["lower", "upper", "space", "hyphen", "strip", "swapsep"], k=rng.randint(1, 2)
        )
        for op in ops:
            if op == "lower":
                text = text.lower()
            elif op == "upper":
                text = text.upper()
            elif op == "strip":
                text = text.replace(" ", "")
            elif op == "swapsep":
                text = text.replace(" ", "-") if " " in text else text.replace("-", " ")
            elif len(text) >= 4:
                cut = rng.randint(2, len(text) - 2)
                sep = " " if op == "space" else "-"
                if text[cut - 1] not in " -" and text[cut] not in " -":
                    text = text[:cut] + sep + text[cut:]
        if (
            text != source
            and allergy_key(text) == allergy_key(source)
            and not is_master_string(text)
        ):
            return text
    return None


# ---- 이웃 성분 ----


def _stem_en(text: str) -> str:
    return "".join(w for w in re.split(r"[^a-z]+", text.lower()) if w and w not in _MODIFIERS_EN)


def _stem_ko(text: str) -> str:
    out = text
    for word in (*_MODIFIERS_KO, *_PARTS_KO):
        out = out.replace(word, "")
    return allergy_key(out)


class _NeighborIndex:
    def __init__(self, master: AllergyMaster, ids: list[str]) -> None:
        self.master = master
        self.keys = {i: allergy_key(master.name_ko(i)) for i in ids if master.name_ko(i)}

    def candidates(self, ingredient_id: str, *, banned: set[str]) -> list[tuple[float, str]]:
        key = allergy_key(self.master.name_ko(ingredient_id))
        scored = [
            (dice(key, other_key), other)
            for other, other_key in self.keys.items()
            if other != ingredient_id and other not in banned
        ]
        return sorted((s for s in scored if s[0] >= NEIGHBOR_MIN_DICE), reverse=True)[
            : NEIGHBOR_TOP_K * 4
        ]

    def variant_suspect(self, a: str, b: str, *, prefix: int = SUSPECT_PREFIX_NEIGHBOR) -> bool:
        """같은 성분의 염 형태·가공·부위 차이일 수 있는 쌍. 사람이 판단하기 전에는 다른 성분이라고 하지 않는다."""
        ka, kb = allergy_key(self.master.name_ko(a)), allergy_key(self.master.name_ko(b))
        short, long = sorted((ka, kb), key=len)
        if len(short) >= 4 and short in long:
            return True
        if len(os.path.commonprefix([ka, kb])) >= SUSPECT_COMMON_PREFIX_KO:
            return True
        stem_a, stem_b = _stem_ko(self.master.name_ko(a)), _stem_ko(self.master.name_ko(b))
        if stem_a and stem_a == stem_b:
            return True
        inci_a, inci_b = self.master.strings(a)[1:2], self.master.strings(b)[1:2]
        if not (inci_a and inci_b):
            return False
        en_a, en_b = _stem_en(inci_a[0]), _stem_en(inci_b[0])
        return bool(len(en_a) >= prefix and len(en_b) >= prefix and en_a[:prefix] == en_b[:prefix])


# ---- 사례 조립 ----


def _unique_strings(master: AllergyMaster, ingredient_id: str) -> list[str]:
    """이름 키가 이 성분(또는 같은 성분)으로만 이어지는 문자열. 모호한 이름은 쓰지 않는다."""
    return [
        s
        for s in master.strings(ingredient_id)
        if allergy_key(s)
        and all(
            master.same_ingredient(ingredient_id, o) for o in master.ids_for_key(allergy_key(s))
        )
    ]


class _KeyTable:
    """`make_typo`의 known_keys: 마스터의 어떤 이름과도 키가 같으면 충돌로 본다."""

    def __init__(self, master: AllergyMaster) -> None:
        self.master = master

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and bool(self.master.ids_for_key(key))


def build_split_cases(
    split: str,
    spl: AllergySplit,
    master: AllergyMaster,
    handwritten: list[HandwrittenVariant],
    *,
    quota: Quota,
    seed: int,
    banned_ids: set[str],
    max_input_chars: int,
) -> BuildResult:
    rng = random.Random(f"{seed}:{split}")
    ids = sorted(spl.dev if split == "dev" else spl.test)
    pool = [i for i in ids if i not in banned_ids and _unique_strings(master, i)]
    result = BuildResult(cases=[], needs_human=[])
    keys = _KeyTable(master)
    neighbor_index = _NeighborIndex(master, [i for i in master.all_ids() if i not in banned_ids])
    drafts: list[tuple[str, str, VariantType, VariantSource]] = []  # (id, input, type, source) 양성
    present = {i for i in ids}

    def fillers(avoid: str, exclude: set[str]) -> list[CaseToken]:
        n = rng.randint(LIST_MIN, LIST_MAX)
        picked: list[CaseToken] = []
        for other in rng.sample(pool, k=len(pool)):
            if other == avoid or other in exclude or master.same_ingredient(avoid, other):
                continue
            if neighbor_index.variant_suspect(avoid, other, prefix=SUSPECT_PREFIX_FILLER):
                continue
            picked.append(
                CaseToken(text=rng.choice(_unique_strings(master, other)), ingredient_id=other)
            )
            if len(picked) == n:
                break
        return picked

    # 1) 직접 작성 변형
    for item in handwritten:
        if item.ingredient_id not in present:
            continue
        if item.confidence == "human_excluded":
            result.dropped["human_excluded"] += 1
            continue
        if item.confidence == "low":
            result.needs_human.append(
                NeedsHuman(
                    kind="handwritten_low_confidence",
                    ingredient_id=item.ingredient_id,
                    text=item.input,
                    reason=item.note or "작성자가 같은 성분인지 확신하지 못했다",
                )
            )
            continue
        other_ids = master.ids_for_key(allergy_key(item.input)) - {item.ingredient_id}
        if any(not master.same_ingredient(item.ingredient_id, o) for o in other_ids):
            result.needs_human.append(
                NeedsHuman(
                    kind="handwritten_collision",
                    ingredient_id=item.ingredient_id,
                    other_id=",".join(sorted(other_ids)),
                    text=item.input,
                    reason="이 이름이 마스터의 다른 성분 이름과 같다",
                )
            )
            continue
        if item.ingredient_id in banned_ids or len(item.input) > max_input_chars:
            result.dropped["handwritten_unusable"] += 1
            continue
        vtype: VariantType = (
            "master_literal" if master.is_master_string(item.input) else item.variant_type
        )
        drafts.append((item.ingredient_id, item.input, vtype, "handwritten"))

    # 2) 스크립트 변형 (오타, 띄어쓰기)
    remaining = max(quota.positives - len(drafts), quota.typo + quota.spacing)
    n_script = max(quota.typo + quota.spacing, round(remaining * 0.8))
    n_master = min(max(quota.positives - len(drafts) - n_script, 0), quota.master_max)
    n_typo = n_script // 2
    n_spacing = n_script - n_typo
    order = rng.sample(pool, k=len(pool))

    def script_input(ingredient_id: str, kind: str) -> str | None:
        strings = [
            s for s in _unique_strings(master, ingredient_id) if len(s) <= max_input_chars - 4
        ]
        strings = [s for s in strings if len(s) >= 6] or strings
        if not strings:
            return None
        source = rng.choice(strings)
        if kind == "master_literal":
            return source
        if kind == "typo":
            return make_typo(source, rng, known_keys=keys)
        return make_spacing_variant(source, rng, is_master_string=master.is_master_string)

    def draw(kind: str, count: int) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for step in range(count * 8):
            ingredient_id = order[(step + len(drafts) * 7) % len(order)]
            text = script_input(ingredient_id, kind)
            if text and len(text) <= max_input_chars:
                out.append((ingredient_id, text))
            else:
                result.dropped[f"{kind}_failed"] += 1
            if len(out) == count:
                break
        return out

    for ingredient_id, text in draw("typo", n_typo):
        drafts.append((ingredient_id, text, "typo", "script"))
    for ingredient_id, text in draw("spacing", n_spacing):
        drafts.append((ingredient_id, text, "spacing", "script"))
    for ingredient_id, text in draw("master_literal", n_master):
        drafts.append((ingredient_id, text, "master_literal", "script"))

    # 3) 양성 사례: 성분표에 같은 성분을 입력과 다른 표기로 넣는다
    cases: list[AllergyCase] = []
    for ingredient_id, text, vtype, source in drafts:
        same_cas = [
            o for o in pool if o != ingredient_id and master.same_ingredient(ingredient_id, o)
        ]
        cross = bool(same_cas) and rng.random() < CROSS_RECORD_RATE
        target_id = rng.choice(same_cas) if cross else ingredient_id
        options = _unique_strings(master, target_id)
        different = [s for s in options if s != text]
        chosen = rng.choice(different or options)
        tokens = fillers(ingredient_id, {target_id})
        tokens.insert(rng.randint(0, len(tokens)), CaseToken(text=chosen, ingredient_id=target_id))
        cases.append(
            AllergyCase(
                id="",
                split=split,
                input=text,
                input_id=ingredient_id,
                variant_type=vtype,
                variant_source=source,
                expected_present=True,
                tokens=tokens,
                label_rule="same_cas" if cross else "same_id",
                list_notation_differs=bool(different),
            )
        )

    # 4) 음성 사례: 성분표에 같은 성분이 없다. 일부는 이웃(비슷하지만 다른) 성분을 넣는다
    neg_kinds: list[str] = ["master_literal", "typo", "spacing"]
    want_neighbors = math.ceil(quota.negatives * NEIGHBOR_SHARE)
    neg_order = rng.sample(pool, k=len(pool))
    made = 0
    for step in range(quota.negatives * 6):
        if made == quota.negatives:
            break
        ingredient_id = neg_order[step % len(neg_order)]
        text = script_input(ingredient_id, neg_kinds[made % 3])
        if not text or len(text) > max_input_chars:
            result.dropped["negative_input_failed"] += 1
            continue
        neighbor_id: str | None = None
        if made < want_neighbors:
            for _, cand in neighbor_index.candidates(ingredient_id, banned=banned_ids):
                if master.same_ingredient(ingredient_id, cand) or not _unique_strings(master, cand):
                    continue
                if neighbor_index.variant_suspect(ingredient_id, cand):
                    result.excluded_neighbors.append(
                        NeedsHuman(
                            kind="neighbor_variant_suspect",
                            ingredient_id=ingredient_id,
                            other_id=cand,
                            text=f"{master.name_ko(ingredient_id)} ↔ {master.name_ko(cand)}",
                            reason="염 형태·가공·부위 차이일 수 있어 다른 성분이라고 단정하지 않는다",
                        )
                    )
                    continue
                neighbor_id = cand
                break
        if made < want_neighbors and neighbor_id is None:
            result.dropped["no_neighbor_skipped"] += 1
            continue
        exclude = {neighbor_id} if neighbor_id else set()
        tokens = fillers(ingredient_id, exclude)
        if neighbor_id:
            tokens.insert(
                rng.randint(0, len(tokens)),
                CaseToken(
                    text=rng.choice(_unique_strings(master, neighbor_id)), ingredient_id=neighbor_id
                ),
            )
        cases.append(
            AllergyCase(
                id="",
                split=split,
                input=text,
                input_id=ingredient_id,
                variant_type=neg_kinds[made % 3],  # type: ignore[arg-type]
                variant_source="script",
                expected_present=False,
                tokens=tokens,
                neighbor_id=neighbor_id,
            )
        )
        made += 1
    rng.shuffle(cases)
    result.cases = [
        c.model_copy(update={"id": f"al-{split}-{n:03d}"}) for n, c in enumerate(cases, 1)
    ]
    seen: set[tuple[str, str]] = set()
    unique_needs: list[NeedsHuman] = []
    for item in result.needs_human:
        key = (item.ingredient_id, item.other_id or item.text)
        if key not in seen:
            seen.add(key)
            unique_needs.append(item)
    result.needs_human = unique_needs
    result.excluded_neighbors = list(
        {(i.ingredient_id, i.other_id): i for i in result.excluded_neighbors}.values()
    )
    return result


def check_quotas(cases: list[AllergyCase], quota: Quota) -> QuotaReport:
    pos = [c for c in cases if c.expected_present]
    neg = [c for c in cases if not c.expected_present]
    by_type = Counter(c.variant_type for c in pos)
    non_master = len(pos) - by_type["master_literal"]
    counts: dict[str, float] = {
        "positives": len(pos),
        "negatives": len(neg),
        "typo": by_type["typo"],
        "spacing": by_type["spacing"],
        "old_name": by_type["old_name"],
        "english_alias": by_type["english_alias"],
        "master_literal": by_type["master_literal"],
        "non_master_ratio": round(non_master / len(pos), 3) if pos else 0.0,
        "neighbor_negatives": sum(1 for c in neg if c.neighbor_id),
    }
    short: list[str] = []
    for name in ("positives", "negatives", "typo", "spacing", "old_name", "english_alias"):
        if counts[name] < getattr(quota, name):
            short.append(f"{name}: {int(counts[name])} < {getattr(quota, name)}")
    if counts["master_literal"] > quota.master_max:
        short.append(f"master_literal: {int(counts['master_literal'])} > 상한 {quota.master_max}")
    if pos and non_master / len(pos) < 2 / 3:
        short.append(f"마스터에 없는 표기 비율 {non_master / len(pos):.2f} < 2/3")
    if neg and counts["neighbor_negatives"] < len(neg) / 2:
        short.append(f"이웃 성분 음성 {int(counts['neighbor_negatives'])} < 음성의 절반")
    return QuotaReport(counts=counts, shortfalls=short)


# ---- 입출력 ----


def load_handwritten(path: Path) -> list[HandwrittenVariant]:
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    items = []
    for row in rows:
        if row["variant_type"] not in ("old_name", "english_alias"):
            raise ValueError(f"알 수 없는 변형 유형: {row['variant_type']}")
        if row["confidence"] not in ("high", "low", "human_confirmed", "human_excluded"):
            raise ValueError(f"알 수 없는 확신도: {row['confidence']}")
        items.append(
            HandwrittenVariant(
                ingredient_id=row["ingredient_id"],
                input=unicodedata.normalize("NFC", row["input"].strip()),
                variant_type=row["variant_type"],  # type: ignore[arg-type]
                confidence=row["confidence"],  # type: ignore[arg-type]
                note=row.get("note", ""),
            )
        )
    return items


DECISIONS_PATH = Path("data/manual/allergy_human_decisions.csv")
HANDWRITTEN_PATH = Path("data/manual/allergy_handwritten.csv")
NEEDS_HUMAN_PATH = Path("data/eval/allergy_needs_human.csv")
EXCLUDED_NEIGHBORS_PATH = Path("data/eval/allergy_excluded_neighbors.csv")
# ADR-044 결정 5의 최소 건수에 여유를 둔 목표. master_max는 마스터 표기 그대로인 양성의 상한이다.
QUOTAS = {
    "test": Quota(
        positives=80,
        negatives=80,
        typo=16,
        spacing=16,
        old_name=10,
        english_alias=10,
        master_max=24,
    ),
    "dev": Quota(
        positives=120,
        negatives=120,
        typo=24,
        spacing=24,
        old_name=13,
        english_alias=13,
        master_max=36,
    ),
}
MIN_QUOTAS = {  # ADR-044가 고정한 최소 (이 아래이면 실패)
    "test": Quota(
        positives=73,
        negatives=73,
        typo=16,
        spacing=16,
        old_name=10,
        english_alias=10,
        master_max=24,
    ),
    "dev": Quota(
        positives=110,
        negatives=110,
        typo=24,
        spacing=24,
        old_name=13,
        english_alias=13,
        master_max=36,
    ),
}


def banned_ids_from(decisions_path: Path, split: AllergySplit) -> set[str]:
    """판정 파일에 오른 모든 레코드(같은 성분·제외 모두)와 분할 때 제외한 성분은 입력·성분표에 쓰지 않는다."""
    banned = set(split.excluded)
    with decisions_path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            banned.update(row["ingredient_ids"].split("|"))
    return banned


def write_cases(path: Path, cases: list[AllergyCase]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(c.model_dump_json() + "\n" for c in cases)
    path.write_text(text, encoding="utf-8", newline="\n")


def read_cases(path: Path) -> list[AllergyCase]:
    return [
        AllergyCase.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def write_needs_human(
    path: Path, items: list[tuple[str, NeedsHuman]], master: AllergyMaster
) -> None:
    fields = [
        "kind",
        "split",
        "ingredient_id",
        "name",
        "other_id",
        "other_name",
        "text",
        "reason",
        "decision",
    ]
    with path.open("w", encoding="utf-8", newline="\n") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for split, item in items:
            writer.writerow(
                {
                    "kind": item.kind,
                    "split": split,
                    "ingredient_id": item.ingredient_id,
                    "name": master.name_ko(item.ingredient_id),
                    "other_id": item.other_id,
                    "other_name": " / ".join(
                        master.name_ko(o) for o in item.other_id.split(",") if o
                    ),
                    "text": item.text,
                    "reason": item.reason,
                    "decision": "",
                }
            )


def main() -> None:
    from flipfact.config import ALLERGY_CASE_SEED, DB_PATH, SERVICE_MAX_ALLERGY_CHARS
    from flipfact.eval.allergy_split import SPLIT_PATH, read_split

    master = AllergyMaster(DB_PATH)
    split = read_split(SPLIT_PATH)
    banned = banned_ids_from(DECISIONS_PATH, split)
    handwritten = load_handwritten(HANDWRITTEN_PATH)
    needs: list[tuple[str, NeedsHuman]] = []
    audit: list[tuple[str, NeedsHuman]] = []
    for name in ("dev", "test"):
        result = build_split_cases(
            name,
            split,
            master,
            handwritten,
            quota=QUOTAS[name],
            seed=ALLERGY_CASE_SEED,
            banned_ids=banned,
            max_input_chars=SERVICE_MAX_ALLERGY_CHARS,
        )
        write_cases(Path(f"data/eval/{name}/allergy_cases.jsonl"), result.cases)
        needs.extend((name, item) for item in result.needs_human)
        audit.extend((name, item) for item in result.excluded_neighbors)
        report = check_quotas(result.cases, MIN_QUOTAS[name])
        print(f"[{name}] {report.counts}")
        print(
            f"[{name}] 못 채운 것: {report.shortfalls or '없음'}  버린 후보: {dict(result.dropped)}"
        )
    write_needs_human(NEEDS_HUMAN_PATH, needs, master)
    write_needs_human(EXCLUDED_NEIGHBORS_PATH, audit, master)
    print(
        f"needs_human {len(needs)}건 → {NEEDS_HUMAN_PATH} / 이웃에서 자동 제외 {len(audit)}쌍(감사용) → {EXCLUDED_NEIGHBORS_PATH}"
    )


if __name__ == "__main__":
    main()
