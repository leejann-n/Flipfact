"""별표 1·2의 검사 범위 밖인 성분을 알아본다. (결정적 규칙)

색소(타르색소 포함)의 사용기준은 별표가 아니라 「화장품의 색소 종류와 기준 및 시험방법」이 정한다.
그래서 별표에서 못 찾았다고 "문제없음"이 아니라 **"별표 1·2 검사 범위 밖"**으로 알려야 한다.
이 모듈은 색소로 보이는 표기만 가려내고, 어느 색소가 허용되는지는 판단하지 않는다.
별표에서 이미 찾은 성분(예: 티타늄디옥사이드 CI 77891의 자외선차단 한도)에는 적용하지 않는다.
"""

import re

OUT_OF_SCOPE_NOTE = (
    "색소는 「화장품의 색소 종류와 기준 및 시험방법」 소관이라 별표 1·2 검사 범위 밖이다. "
    "허용 여부를 판단하지 않았다."
)
# 한글 타르색소 표기: 황색4호, 적색 102호, 청색1호 ...
KOREAN_DYE_PATTERN = re.compile(
    r"^(적색|황색|청색|녹색|자색|등색|흑색|갈색)\s*\d+(?:-\d+)?\s*호(?:의\s*알루미늄레이크)?$"
)
# 컬러인덱스 번호: CI 42090, Cl 15985 (다섯 자리)
COLOR_INDEX_PATTERN = re.compile(r"^(?:CI|Cl|C\.I\.)\s*\d{5}$", re.IGNORECASE)


def is_color_additive(raw: str) -> bool:
    """색소로 보이는 표기인가. 표기 모양만 본다."""
    text = raw.strip()
    return bool(KOREAN_DYE_PATTERN.match(text) or COLOR_INDEX_PATTERN.match(text))
