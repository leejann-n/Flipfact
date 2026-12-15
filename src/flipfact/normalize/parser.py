# ruff: noqa: E501  (한국어 설명 줄 길이)
"""성분표 원문을 성분 토큰으로 나누는 파서. (LLM·사전 없이 규칙만 쓴다)

원문의 오탈자·마침표·붙은 각주는 고치지 않는다. 철자 보정은 정규화(매처)의 몫이고,
파서는 "어디까지가 성분 하나인가"만 결정한다. 애매한 구분자는 보수적으로 둔다.

- `,` 구분. 단 숫자,숫자(`1,2-헥산다이올`)와 괄호 안 쉼표는 이름의 일부다.
- `/`와 `·`는 **양옆에 공백이 있을 때만** 구분자다. `병풀꽃/잎/줄기추출물`, `water/eau`는 한 이름이고,
  `/`로 나눈 후보는 `alternatives`에 남겨 매처가 시도할 수 있게 한다.
- `|`는 염모제의 제1제·제2제 같은 구성 구분이다. `part`에 제 이름을 남긴다.
- 줄바꿈: 쉼표 목록이면 단어 중간의 줄바꿈이므로 붙이고(한글끼리는 공백 없이), 쉼표가 없으면 구분자다.
- 괄호 안이 단위가 붙은 농도(`2%`, `4,762 ppm`)일 때만 `concentration`으로 분리한다. 그 밖의 괄호는 이름에 남긴다.
"""

import re

from pydantic import BaseModel, ConfigDict

PART_SEPARATOR = "|"
_JOINED = "\u2063"  # 줄바꿈을 붙인 자리를 표시하는 보이지 않는 문자(결과에는 남기지 않는다)
_PART_LABEL = re.compile(r"^\s*(제\s*\d+\s*제(?:\s*\([^)]*\))?)\s*")
_CONCENTRATION = re.compile(
    r"\s*\(\s*(\d[\d,]*(?:\.\d+)?\s*(?:%|ppm|ppb|mg|g|ml))\s*\)", re.IGNORECASE
)
_LEADING_MARKS = re.compile(r"^\s*([*†‡]+)\s*")
_TRAILING_MARKS = re.compile(r"\s*([*†‡]+)\s*$")
_HANGUL = re.compile(r"[가-힣]")
_LINE_BREAK = re.compile(r"[ \t]*\r?\n[ \t]*")
_SPACED_SLASH_OR_DOT = re.compile(r"\s+[/·]\s+|^[/·]\s+|\s+[/·]$")


class IngredientToken(BaseModel):
    """파서 결과 한 개. 모듈 경계(파서 → 매처)를 넘는 데이터."""

    model_config = ConfigDict(frozen=True)

    index: int
    raw: str  # 구분자로 잘라낸 그대로(줄바꿈 정리 후)
    text: str  # 농도·표시(*)를 뗀 성분명
    concentration: str | None = None
    marks: str | None = None
    part: str | None = None
    alternatives: tuple[str, ...] = ()
    had_linebreak: bool = False


def parse_ingredients(raw: str) -> list[IngredientToken]:
    tokens: list[IngredientToken] = []
    for part_label, part_text in _split_parts(raw):
        for piece in _split_pieces(_join_line_breaks(part_text)):
            tokens.append(_build_token(len(tokens), piece, part_label))
    return tokens


def _split_parts(raw: str) -> list[tuple[str | None, str]]:
    parts: list[tuple[str | None, str]] = []
    for chunk in _split_outside_parentheses(raw, PART_SEPARATOR):
        label_match = _PART_LABEL.match(chunk)
        if label_match:
            label = re.sub(r"\s+", "", label_match.group(1))
            parts.append((label, chunk[label_match.end() :]))
        else:
            parts.append((None, chunk))
    return parts


def _join_line_breaks(text: str) -> str:
    """쉼표 목록이면 줄바꿈을 이름 안의 줄바꿈으로 보고 붙인다. 쉼표가 없으면 구분자로 둔다."""
    if "," not in text:
        return text

    def replace(match: re.Match[str]) -> str:
        before = text[: match.start()].rstrip()[-1:]
        after = text[match.end() :][:1]
        if before == "," or after == ",":
            return " "
        if _HANGUL.fullmatch(before) and _HANGUL.fullmatch(after):
            return _JOINED
        return " " + _JOINED

    return _LINE_BREAK.sub(replace, text.strip())


def _split_pieces(text: str) -> list[str]:
    pieces: list[str] = []
    for line in re.split(r"\r?\n", text) if "," not in text else [text]:
        for chunk in _split_spaced(line):
            pieces.extend(_split_commas(chunk))
    return [p.strip() for p in pieces if p.strip()]


def _split_spaced(text: str) -> list[str]:
    """양옆에 공백이 있는 `/`, `·`만 구분자로 쓴다."""
    return _SPACED_SLASH_OR_DOT.split(text)


def _split_commas(text: str) -> list[str]:
    pieces: list[str] = []
    depth = 0
    start = 0
    for i, ch in enumerate(text):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            if 0 < i < len(text) - 1 and text[i - 1].isdigit() and text[i + 1].isdigit():
                continue  # 1,2-헥산다이올
            pieces.append(text[start:i])
            start = i + 1
    pieces.append(text[start:])
    return pieces


def _split_outside_parentheses(text: str, separator: str) -> list[str]:
    pieces: list[str] = []
    depth = 0
    start = 0
    for i, ch in enumerate(text):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch == separator and depth == 0:
            pieces.append(text[start:i])
            start = i + 1
    pieces.append(text[start:])
    return [p for p in pieces if p.strip()]


def _build_token(index: int, piece: str, part: str | None) -> IngredientToken:
    had_linebreak = _JOINED in piece
    piece = piece.replace(_JOINED, "")
    text = piece
    marks = ""
    leading_match = _LEADING_MARKS.match(text)
    if leading_match:
        marks += leading_match.group(1)
        text = text[leading_match.end() :]
    trailing_match = _TRAILING_MARKS.search(text)
    if trailing_match:
        marks += trailing_match.group(1)
        text = text[: trailing_match.start()]
    concentration = None
    concentration_match = _CONCENTRATION.search(text)
    if concentration_match:
        concentration = concentration_match.group(1).strip()
        text = text[: concentration_match.start()] + text[concentration_match.end() :]
    text = text.strip()
    alternatives = tuple(p.strip() for p in text.split("/")) if "/" in text else ()
    return IngredientToken(
        index=index,
        raw=piece,
        text=text,
        concentration=concentration,
        marks=marks or None,
        part=part,
        alternatives=alternatives,
        had_linebreak=had_linebreak,
    )
