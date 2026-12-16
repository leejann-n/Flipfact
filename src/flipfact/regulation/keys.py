"""규정 검사용 이름 키와 CAS 처리. 별표 이름과 제품 성분표 토큰을 같은 키로 맞춘다.

두 단계 키를 쓴다. 어느 단계에서 맞았는지를 결과에 남기기 위해서다.
- `exact_key`: 대소문자·공백·하이픈·괄호 등 기호 차이만 없앤다. `로즈 케톤-3` == `로즈케톤-3`.
- `variant_key`: exact_key에 더해 구명칭(나트륨→소듐, 메칠→메틸)과 염료 번호 표기도 맞춘다

이 키는 **판정용**이다. 교차 대조 보고용 `name_match`보다 엄격하게 두었다. 키가 같다는 것은 "표기가
같다"는 뜻이지 "같은 물질이다"를 증명하지 않는다(같은 이름의 다른 물질이 있을 수 있다).
"""

import re

from flipfact.normalize.keys import normalize_key
from flipfact.regulation.legacy_names import DYE_COLORS, SPELLING_VARIANTS, replace_once_per_site
from flipfact.regulation.name_match import GROUP_SUFFIXES

_NUMBER_LABEL = re.compile(r"no(?=\d)")  # "No. 1" -> "no1" -> "1"
_NUMBER_SUFFIX = re.compile(r"(?<=\d)호")  # "1호" -> "1"
_CAS_PATTERN = re.compile(r"(?<![\d-])(\d{2,7})-(\d{2})-(\d)(?![\d-])")


def exact_key(text: str) -> str:
    """기호·공백·대소문자 차이를 없앤 키."""
    return normalize_key(text)


def variant_key(text: str) -> str:
    """구명칭과 염료 표기를 현행으로 맞춘 키."""
    key = _NUMBER_LABEL.sub("", exact_key(text))
    for old, new in (*SPELLING_VARIANTS, *DYE_COLORS):
        key = replace_once_per_site(key, old, new)
    return _NUMBER_SUFFIX.sub("", key)


def group_stem(key: str, *, min_length: int) -> str | None:
    """키 끝의 군 표기(`및그염류` 등)를 지운 어간. 군 표기가 없거나 어간이 짧으면 None.

    입력은 `variant_key`의 결과다. 군 표기를 반복해서 지운다(`X 및 그 유도체 및 그 염류`).
    """
    stem = key
    changed = True
    while changed:
        changed = False
        for suffix in GROUP_SUFFIXES:
            if not stem.endswith(suffix):
                continue
            if len(stem) - len(suffix) < min_length:
                # 긴 군 표기를 지우면 어간이 너무 짧다. 더 짧은 군 표기로 넘어가면 `납및그`처럼
                # 군 표기의 일부가 남은 엉뚱한 어간이 되므로 여기서 멈춘다.
                return stem if stem != key else None
            stem = stem[: -len(suffix)]
            changed = True
            break
    return stem if stem != key else None


def is_valid_cas(cas: str) -> bool:
    """CAS 번호 형식과 검증 숫자(체크섬)가 맞는지."""
    match = _CAS_PATTERN.fullmatch(cas)
    if not match:
        return False
    digits = (match.group(1) + match.group(2))[::-1]
    checksum = sum(int(d) * (i + 1) for i, d in enumerate(digits)) % 10
    return checksum == int(match.group(3))


def extract_cas_numbers(text: str) -> list[str]:
    """텍스트에서 검증 숫자가 맞는 CAS 번호를 찾는다. 형식만 같고 체크섬이 틀린 것은 버린다."""
    found = (f"{a}-{b}-{c}" for a, b, c in _CAS_PATTERN.findall(text))
    return [cas for cas in dict.fromkeys(found) if is_valid_cas(cas)]
