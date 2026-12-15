"""정규화 키: 표기 차이(대소문자, 띄어쓰기, 하이픈·기호)를 없앤 비교용 문자열.

이 키가 같으면 "같은 이름"으로 본다. 어떤 문자를 버리는지가 곧 Stage 1의 정확 일치 범위다.
- NFKC로 전각·호환 문자를 통일하고 소문자로 바꾼다.
- 한글, 영숫자, 그리스 문자(α-토코페롤과 β-토코페롤이 같아지지 않게)만 남기고 나머지는 버린다.
  공백, 하이픈(‐ – — 포함), 괄호, 마침표, 쉼표 등이 여기에 해당한다.
"""

import re
import unicodedata

_DROP = re.compile(r"[^0-9a-zͰ-Ͽ가-힣]")


def normalize_key(text: str) -> str:
    return _DROP.sub("", unicodedata.normalize("NFKC", text).lower())
