"""OCR이 읽은 글에서 성분 이름을 뽑는다. 평가(`eval/`)와 에이전트의 extract 노드가 같은 함수를 쓴다.

구간 추출 → 파서 → 각주·붙은 이름 정리 순서이고, 읽지 못했다는 설명은 마지막에 따로 거른다.
외부 호출은 없다(ADR-033: 채택한 b가 못 읽을 때 성분 대신 설명 문장을 답하기 때문이다).
"""

import re

from pydantic import BaseModel

from flipfact import config
from flipfact.normalize.parser import parse_ingredients
from flipfact.ocr.section import extract_ingredient_section

_COMMA = re.compile(r",(?!\d)")  # "1,2-헥산다이올"은 나누지 않는다
_PERCENT_BREAK = re.compile(r"(\d[ \t]*%)[ \t]*\r?\n")  # 함량 뒤 줄바꿈은 성분의 끝이다

# 성분 이름에는 나오지 않는 표시와 문장 끝. dev에서 b가 못 읽을 때 낸 문장을 바탕으로 정했다.
_UNREADABLE = re.compile(
    r"\[\s*\?\s*\]"  # [?]
    r"|판독|읽을\s*수|옮길\s*수|옮겨|다시\s*(?:찍|촬영)|초점|흐려|흐릿|반사|해상도"
    r"|습니다|세요|주시면|요청하신"
    r"|illegible|unreadable|not\s+legible|cannot|can't|unable|please|blurry",
    re.IGNORECASE,
)


class OcrIngredients(BaseModel):
    """사진에서 읽은 성분. `dropped`는 설명 문장이나 읽지 못한 표시라 뺀 항목 수다."""

    names: list[str]
    dropped: int = 0

    @property
    def text(self) -> str:
        """다음 단계(파서)가 텍스트 입력과 같은 방법으로 읽을 수 있는 쉼표 목록."""
        return ", ".join(self.names)


def ingredient_names(text: str) -> list[str]:
    """파서 결과. 잘린 라벨 때문에 괄호 짝이 안 맞아 뭉친 이름은 쉼표에서 다시 나눈다."""
    names = []
    section = _PERCENT_BREAK.sub(r"\1, ", extract_ingredient_section(text))
    for token in parse_ingredients(section):
        name = token.text.lstrip("* ").split("*")[0].strip()  # "*"부터는 각주다
        if not name:
            continue
        parts = [p.strip() for p in _COMMA.split(name)]
        cut = any(p.count("(") != p.count(")") for p in parts)
        # 조각이 모두 길어야 나눈다. CI (77491, 77492)처럼 괄호 안의 짧은 나열은 한 이름이다
        long = all(len(p) >= config.OCR_GLUED_NAME_MIN_CHARS for p in parts)
        names += parts if len(parts) > 2 and cut and long else [name]
    return names


def drop_unreadable(names: list[str]) -> tuple[list[str], int]:
    """읽지 못했다는 설명과 `[?]`·`[판독 어려움]`이 든 이름을 빼고, 몇 개 뺐는지 함께 돌려준다."""
    kept = [n for n in names if not _UNREADABLE.search(n)]
    return kept, len(names) - len(kept)


def read_ingredients(ocr_text: str) -> OcrIngredients:
    kept, dropped = drop_unreadable(ingredient_names(ocr_text))
    return OcrIngredients(names=kept, dropped=dropped)
