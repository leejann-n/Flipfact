"""규정 성분명 비교 규칙. (식약처 별표 ↔ 식약처 규제정보 API)

두 출처는 같은 물질을 다르게 적는다. 실제 데이터(2026-12-15)에서 확인한 차이:
- **표기법**: 별표는 옛 외래어 표기(메칠, 에칠, 디아미노, 트리, 니트로, 히드록시, 에스텔),
  API는 현행 표기(메틸, 에틸, 다이아미노, 트라이, 나이트로, 하이드록시, 에스터)를 쓴다.
- **문자**: 공백, 전각 문자, 하이픈·쉼표·괄호가 다르다.
- **염료 이름**: `솔벤트블루 35`(별표)와 `솔벤트청색35호`(API), `No. 1`과 `1호`.
- **군 표기**: 별표는 `X 및 그 염류`처럼 군으로, API는 개별 물질 또는 `X, 그 염류 및 에스텔류`로
  쓴다. 별표는 이름 뒤에 `(예 : Y)`로 대표 물질을 적기도 한다.

비교는 느슨한 단계로 나눠 **어느 단계에서 처음 일치했는지**를 보고한다. 단계가 올라갈수록 같은
물질일 가능성은 낮아진다. 이 함수들은 두 출처를 비교해 일치율을 재는 용도(보고 전용)이며,
규정 검사의 판정에 쓰지 않는다. 규칙은 실제 불일치 목록을 살펴보고 만들었기 때문에 일치율을
높이려는 규칙이 과하게 맞춰졌을 수 있다. 그래서 단계별 누적 일치율을 함께 기록한다.
"""

import re
import unicodedata
from enum import IntEnum

from flipfact.regulation.legacy_names import (
    DYE_COLORS,
    SPELLING_VARIANTS,
    replace_once_per_site,
)

MIN_KEY_LENGTH = 2  # 이보다 짧은 키는 우연히 겹치기 쉬워 쓰지 않는다


class MatchLevel(IntEnum):
    EXACT = 0  # 정규화(NFKC, 공백 제거, 소문자)한 이름이 같다
    VARIANT = 1  # 표기법·문자 차이를 없앤 이름이 같다
    GROUP = 2  # 군 표기(`및 그 염류` 등)와 `(예 : ...)`를 풀어서 같다


# 군 표기 꼬리. 긴 것부터 지운다.
GROUP_SUFFIXES: tuple[str, ...] = (
    "및그염류",
    "그염류",
    "및그에스터류",
    "그에스터류",
    "및그유도체",
    "그유도체",
    "및그동족체",
    "염류",
    "에스터류",
    "유도체",
)
_EXAMPLE = re.compile(r"\(\s*예\s*[:：]\s*([^)]*)\)")
_EXAMPLE_SPLIT = re.compile(r"[,;、]")
_NOT_NAME_CHARS = re.compile(r"[^0-9a-z가-힣]")
_NUMBER_LABEL = re.compile(r"no\.?(?=\d)")  # "No. 1" -> "1"
_NUMBER_SUFFIX = re.compile(r"(?<=\d)호")  # "1호" -> "1"
# 끝의 괄호 한 덩어리. 안에 괄호가 한 단계 더 있어도 된다. 예: "(옥시비스[클로로메탄])"
_TRAILING_PARENTHESIS = re.compile(r"\s*[(\[](?:[^()\[\]]|[(\[][^()\[\]]*[)\]])*[)\]]\s*$")


def simple_key(name: str) -> str:
    """가장 엄격한 키: 전각 정리, 공백 제거, 소문자."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name)).lower()


def variant_key(name: str) -> str:
    """표기법과 문자 차이를 없앤 키: 옛 표기를 현행으로 바꾸고 이름이 아닌 문자를 지운다."""
    key = _NUMBER_LABEL.sub("", simple_key(name))
    for old, new in (*SPELLING_VARIANTS, *DYE_COLORS):
        key = replace_once_per_site(key, old, new)
    return _NOT_NAME_CHARS.sub("", _NUMBER_SUFFIX.sub("", key))


def group_stem(key: str) -> str:
    """키 끝의 군 표기(`및그염류` 등)를 반복해서 지운다. 남는 글자가 너무 짧으면 지우지 않는다."""
    changed = True
    while changed:
        changed = False
        for suffix in GROUP_SUFFIXES:
            if key.endswith(suffix) and len(key) - len(suffix) >= MIN_KEY_LENGTH:
                key = key[: -len(suffix)]
                changed = True
    return key


def strip_trailing_parenthesis(name: str) -> str:
    """이름 끝의 괄호 한 덩어리(약칭, 별명, 제외 조건)를 지운다. 없으면 그대로 둔다."""
    text = unicodedata.normalize("NFKC", name)
    return _TRAILING_PARENTHESIS.sub("", text, count=1)


def split_examples(name: str) -> tuple[str, list[str]]:
    """`이름 (예 : A, B)`를 이름과 예시 목록으로 나눈다. 예시가 없으면 목록은 비어 있다."""
    text = unicodedata.normalize("NFKC", name)
    examples = [
        part.strip()
        for match in _EXAMPLE.finditer(text)
        for part in _EXAMPLE_SPLIT.split(match.group(1))
        if part.strip()
    ]
    return _EXAMPLE.sub("", text), examples


def name_keys(name: str, level: MatchLevel) -> set[str]:
    """이름 하나가 `level` 단계에서 가질 수 있는 비교 키 집합. 두 이름의 키가 겹치면 일치다."""
    if level == MatchLevel.EXACT:
        keys = {simple_key(name)}
    else:
        base, examples = split_examples(name) if level == MatchLevel.GROUP else (name, [])
        keys = {variant_key(part) for part in [base, *examples]}
        if level == MatchLevel.GROUP:
            keys |= {variant_key(strip_trailing_parenthesis(base))}
            keys |= {group_stem(key) for key in keys}
    return {key for key in keys if len(key) >= MIN_KEY_LENGTH}


def english_key(name: str) -> str | None:
    """영문명 키: 영문자가 3자 이상 있는 이름만 비교한다. 그렇지 않으면 None."""
    key = _NOT_NAME_CHARS.sub("", simple_key(name))
    return key if re.search(r"[a-z]{3}", key) else None
