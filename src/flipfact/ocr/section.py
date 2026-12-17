"""OCR로 읽은 전체 글에서 전성분 구간만 잘라낸다. (규칙만 쓴다)

- 한국어 머리말이 있으면 그 목록을 쓴다(ADR-028: 한국어·영문 병기면 한국어가 정답).
- 라틴 머리말은 콜론·닫는 괄호·줄 끝이 뒤따를 때만 인정한다. 각주의 "Ingrédients certifiés bio"를
  머리말로 보지 않기 위해서다.
- 구간은 사용 방법·주의 사항 같은 다음 항목에서 끝난다.
- 구간 안의 머리말(Active/Inactive)은 쉼표로 바꾼다.
"""

import re

_KOREAN_HEADING = re.compile(r"[\[【<(]?\s*(?:전|모든)\s*성분\s*[\]】>)]?\s*[:：]?")
_WORD = r"(?:(?:active|inactive)\s+)?(?:ingr[eé]dient(?:s|es|i|en)?|inci|inhaltsstoffe)"
_LATIN_HEADING = re.compile(
    rf"(?:{_WORD}\s*/\s*)*{_WORD}[ \t]*(?:[\]】>)][ \t]*[:：]?|[:：]|(?=\r?\n))",
    re.IGNORECASE,
)
_END = re.compile(
    r"[\[【]?\s*(?:사용\s*방법|사용법|사용\s*시|주의\s*사항|용량|내용량|제조|책임\s*판매|분리\s*배출|소비자"
    r"|how\s+to\s+use|directions|warnings?|caution|made\s+in|distributed\s+by|manufactured"
    r"|mode\s+d['’]emploi|anwendung|modo\s+de\s+empleo)",
    re.IGNORECASE,
)


def extract_ingredient_section(text: str) -> str:
    """머리말도 다음 항목도 없으면(이미 목록만 있으면) 그대로 돌려준다."""
    korean = _KOREAN_HEADING.search(text)
    heading = korean or _LATIN_HEADING.search(text)
    start = heading.end() if heading else 0
    ends = [
        m.start()
        for p in (_END, *((_LATIN_HEADING,) if korean else ()))
        if (m := p.search(text, start))
    ]
    end = min(ends, default=len(text))
    if not heading and end == len(text):
        return text
    section = _LATIN_HEADING.sub(", ", text[start:end]).strip(" \t\r\n,[【")
    return section or text
