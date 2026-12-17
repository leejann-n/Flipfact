"""OCR로 읽은 전체 글에서 전성분 구간만 잘라낸다. (규칙만 쓴다)

- 한국어 머리말이 있으면 그 목록을 쓴다(ADR-028: 한국어·영문 병기면 한국어가 정답).
- 라틴 머리말은 콜론·닫는 괄호·줄 끝이 뒤따를 때만 인정한다. 각주의 "Ingrédients certifiés bio"를
  머리말로 보지 않기 위해서다.
- 구간은 사용 방법·주의 사항 같은 다음 항목에서 끝난다.
- 구간 안의 머리말(Active/Inactive)은 쉼표로 바꾼다.
"""

import re

# "전성분"은 콜론이 없어도, 그냥 "성 분"은 콜론이 있고 앞이 한글이 아닐 때만 머리말이다
_KOREAN_HEADING = re.compile(
    r"[\[【<(]?\s*(?:전|모든)\s*성분\s*[\]】>)]?\s*[:：]?|(?<![가-힣])성[ \t]*분[ \t]*[:：]"
)
_DOTS = re.compile(r"[·・•ㆍ]")
_WORD = r"(?:(?:active|inactive)\s+)?(?:ingr[eé]dient(?:s|es|i|en)?|inci|inhaltsstoffe)"
_LATIN_HEADING = re.compile(
    rf"(?:{_WORD}\s*/\s*)*{_WORD}[ \t]*(?:[\]】>)][ \t]*[:：]?|[:：]|(?=\r?\n))",
    re.IGNORECASE,
)
# 의약외품 표기(Drug Facts)는 유효성분과 그 밖의 성분을 따로 적고 사이에 경고문이 온다
_INACTIVE_HEADING = re.compile(
    r"inactive\s+ingredients?(?:\s*/\s*ingr[eé]dients?\s+inactifs?)?[ \t]*[:：]?", re.IGNORECASE
)
_ACTIVE_HEADING = re.compile(r"(?<![a-z])active\s+ingredients?", re.IGNORECASE)
_PERCENT = re.compile(r"\d\s*%")
_END = re.compile(
    r"[\[【]?\s*(?:사용\s*방법|사용법|사용\s*시|사용\s*전|주의\s*사항|용량|내용량|제조|책임\s*판매|분리\s*배출|소비자"
    r"|how\s+to\s+use|directions|warnings?|caution|made\s+in|distributed\s+by|manufactured"
    r"|mode\s+d['’]emploi|anwendung|modo\s+de\s+empleo)",
    re.IGNORECASE,
)


def extract_ingredient_section(text: str) -> str:
    """머리말도 다음 항목도 없으면(이미 목록만 있으면) 그대로 돌려준다."""
    korean = _KOREAN_HEADING.search(text)
    inactive = _INACTIVE_HEADING.search(text)
    if inactive and not korean:
        return _drug_facts(text, inactive)
    heading = korean or _LATIN_HEADING.search(text)
    start = heading.end() if heading else 0
    ends = [
        m.start()
        for p in (_END, *((_LATIN_HEADING,) if korean else ()))
        if (m := p.search(text, start))
    ]
    end = min(ends, default=len(text))
    if not heading and end == len(text):
        return _split_dots(text)
    section = _LATIN_HEADING.sub(", ", text[start:end]).strip(" \t\r\n,[【*")
    return _split_dots(section or text)


def _drug_facts(text: str, inactive: re.Match[str]) -> str:
    """유효성분 칸에 함량(%) 줄이 있으면 그 줄만 쓴다(용도 칸과 경고문이 섞여 읽힌다)."""
    actives: list[str] = []
    if active := _ACTIVE_HEADING.search(text, 0, inactive.start()):
        between = text[active.end() : inactive.start()].lstrip(" \t:：")
        actives = [line for line in between.splitlines() if _PERCENT.search(line)]
        if not actives:
            warning = _END.search(between)
            actives = [between[: warning.start()] if warning else between]
    end = _END.search(text, inactive.end())
    rest = text[inactive.end() : end.start() if end else len(text)]
    return ", ".join(part.strip(" \t\r\n,") for part in (*actives, rest) if part.strip())


def _split_dots(section: str) -> str:
    """쉼표 대신 가운뎃점으로 나눈 목록만 바꾼다. 쉼표 목록 속의 점은 성분명의 일부일 수 있다."""
    dots = len(_DOTS.findall(section))
    if dots >= 3 and dots > section.count(","):
        return _DOTS.sub(", ", section)
    return section
