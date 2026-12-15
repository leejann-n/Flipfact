"""「화장품 안전기준 등에 관한 규정」 별표 1·2(HWPX)를 항목 단위로 파싱한다.

HWPX는 XML을 압축한 형식이라 표의 셀 위치(`cellAddr`)와 병합(`cellSpan`)이 그대로 남아 있다.
PDF는 줄바꿈이 깨져서 구조 파싱에 쓰지 않는다. (사람 대조용)

항목 하나는 "원료명 셀이 있는 행"에서 시작하고, 원료명 셀이 없는 다음 행들(CAS만 더 있는 행)을
같은 항목으로 묶는다. 원료명 셀이 세로로 병합되어 있기 때문이다.

원칙: 원문 텍스트(`*_raw`)는 항상 보존한다. 원문 자체의 오기는 고치지 않고 `flags`로 표시한다.
파싱이 틀린 곳만 `data/manual/`의 보정 파일로 고친다.
"""

import re
import zipfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET

from pydantic import BaseModel, Field

from flipfact.ingest.ingredients import cas_checksum_valid, clean_text, parse_cas_numbers

CONTENT_PATH = "Contents/section0.xml"
HEADING_PREFIX = "*"
NOTE_START = "※"
# 별표 2의 표 소제목(공백·"성분" 제거 후) → 구분 이름
CATEGORY_BY_HEADING = {
    "보존제": "보존제",
    "자외선차단": "자외선 차단",
    "염모제": "염모제",
    "기타": "기타",
}
DEFINITION_TERMS = ("염류", "에스텔류")

_SIMPLE_PERCENT = re.compile(r"^(\d+(?:\.\d+)?)\s*%$")
_FOOTNOTE_TAIL = re.compile(r"\s*(\d{1,2})\)\s*$")
_FOOTNOTE_NOTE = re.compile(r"^\d+\.\s*(\d{1,2})\)\s*표시는\s*(.+)$")
_NEW_MARK = re.compile(r"\(\s*신설\s*\)")
_EC_LIKE = re.compile(r"^\d{3}-\d{3}-\d$")
_CAS_FULL = re.compile(r"^\d{2,7}-\d{2}-\d$")
_CAS_SPLIT = re.compile(r"[\s,;/]+")


class AnnexSource(BaseModel):
    """출처 정보. 모든 항목에 붙어서 근거(`source_id`)가 된다."""

    law_name: str
    notice_no: str
    effective_date: date


class AnnexEntry(BaseModel):
    id: str
    source_id: str
    annex: int
    category: str | None
    seq: int
    name_raw: str
    name: str  # 첫 줄. 여러 원료가 한 칸에 묶인 경우는 name_lines에 전부 있다
    name_lines: list[str] = Field(default_factory=list)
    footnote_marks: list[str] = Field(default_factory=list)
    is_new: bool = False
    limit_raw: str | None = None
    limit_percent: float | None = None  # 단순 "N%"만 수치로 해석한다
    note_raw: str | None = None
    cas_raw: list[str] = Field(default_factory=list)
    cas_numbers: list[str] = Field(default_factory=list)
    chemical_names: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)


class AnnexTable(BaseModel):
    annex: int
    category: str | None
    heading: str | None
    entries: list[AnnexEntry]
    notes: list[str] = Field(default_factory=list)  # 유의사항 원문
    definitions: dict[str, str] = Field(default_factory=dict)  # 염류·에스텔류 정의 원문
    footnotes: dict[str, str] = Field(default_factory=dict)  # 각주 표시 → 내용


# ---- XML 읽기 -------------------------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


_EQUATION_NOISE = re.compile(r"[\s{}_]")


def _equation_text(equation: ET.Element) -> str:
    """한글 수식의 스크립트를 읽을 수 있는 글자로 바꾼다.

    수식은 `<hp:t>`가 아니라 `<hp:equation><hp:script>`에 들어 있다. 이를 읽지 않으면
    `벤잘코늄클로라이드 (C10)`이 `벤잘코늄클로라이드 ()`가 된다. 별표 2에서는 아래첨자
    표기(`C _{10}`, `{}_{C _{22}}`)만 쓰이므로 공백·중괄호·밑줄을 지워 `C10`으로 만든다.
    """
    script = "".join(e.text or "" for e in equation.iter() if _local(e.tag) == "script")
    return _EQUATION_NOISE.sub("", script)


def _has_equation(element: ET.Element) -> bool:
    return any(_local(e.tag) == "equation" for e in element.iter())


def _text(element: ET.Element) -> str:
    """요소 안의 글자를 문서 순서대로 모은다. 중첩된 표(tbl) 안은 읽지 않는다."""
    parts: list[str] = []

    def walk(node: ET.Element, inside_t: bool) -> None:
        name = _local(node.tag)
        if name == "tbl":
            return
        if name == "equation":
            parts.append(_equation_text(node))
            return
        is_t = name == "t"
        if is_t and node.text:
            parts.append(node.text)
        elif name == "lineBreak":
            parts.append("\n")
        elif name == "tab":
            parts.append("\t")
        elif name in ("fwSpace", "nbSpace"):
            parts.append(" ")
        for child in node:
            walk(child, inside_t or is_t)
            if (inside_t or is_t) and child.tail:
                parts.append(child.tail)

    walk(element, False)
    return "".join(parts)


class _Cell(BaseModel):
    col: int
    row: int
    row_span: int
    paragraphs: list[str]
    has_equation: bool = False


def _cell(tc: ET.Element) -> _Cell:
    addr = next(e for e in tc if _local(e.tag) == "cellAddr")
    span = next(e for e in tc if _local(e.tag) == "cellSpan")
    sub = next(e for e in tc if _local(e.tag) == "subList")
    paragraphs = [t for p in sub if _local(p.tag) == "p" if (t := _text(p).strip())]
    return _Cell(
        col=int(addr.attrib["colAddr"]),
        row=int(addr.attrib["rowAddr"]),
        row_span=int(span.attrib["rowSpan"]),
        paragraphs=paragraphs,
        has_equation=_has_equation(sub),
    )


def _find_tables(paragraph: ET.Element) -> list[ET.Element]:
    """문단 안의 최상위 표. 표 안의 표는 찾지 않는다."""
    found: list[ET.Element] = []

    def walk(node: ET.Element) -> None:
        for child in node:
            if _local(child.tag) == "tbl":
                found.append(child)
            else:
                walk(child)

    walk(paragraph)
    return found


def _rows(tbl: ET.Element) -> list[list[_Cell]]:
    return [
        [_cell(tc) for tc in tr if _local(tc.tag) == "tc"] for tr in tbl if _local(tr.tag) == "tr"
    ]


def _events(path: Path) -> Iterator[tuple[str, ET.Element | str, str]]:
    """문서를 ("table", 표, 같은 문단의 표 밖 글자) 또는 ("para", 글자, "")의 순서로 돌려준다."""
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read(CONTENT_PATH))
    for paragraph in root:
        if _local(paragraph.tag) != "p":
            continue
        own_text = _text(paragraph).strip()
        tables = _find_tables(paragraph)
        if tables:
            for tbl in tables:
                yield "table", tbl, own_text
        elif own_text:
            yield "para", own_text, ""


# ---- 해석 ----------------------------------------------------------------------------------

_COLUMN_KEYS = (
    ("name", "원료명"),
    ("limit", "사용한도"),
    ("limit", "농도상한"),
    ("note", "비고"),
    ("cas", "CAS"),
    ("chem", "화학물질명"),
)


def _column_map(header: list[_Cell]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for cell in header:
        title = re.sub(r"\s+", "", "".join(cell.paragraphs))
        for field, key in _COLUMN_KEYS:
            if key in title:
                mapping[cell.col] = field
                break
    if "name" not in mapping.values():
        raise ValueError(f"표 머리글에서 '원료명' 열을 찾지 못했다: {header!r}")
    return mapping


def _strip_name(raw: str, known_marks: set[str]) -> tuple[str, list[str], bool]:
    """원료명에서 `(신설)`과 끝의 각주 표시(`1)`)를 분리한다.

    각주 표시는 그 표의 유의사항에 정의된 번호만 인정한다. `(No. 1)`처럼 이름에 들어 있는
    괄호를 각주로 오해하지 않도록, 앞부분의 괄호가 닫혀 있거나 `)`로 끝날 때만 뗀다.
    """
    text = raw
    is_new = bool(_NEW_MARK.search(text))
    text = _NEW_MARK.sub("", text)
    marks: list[str] = []
    match = _FOOTNOTE_TAIL.search(text)
    if match and match.group(1) in known_marks:
        head = text[: match.start()]
        if head.count("(") <= head.count(")") or head.rstrip().endswith(")"):
            marks.append(match.group(1))
            text = head
    return clean_text(text) or "", marks, is_new


def _join(paragraphs: list[str]) -> str | None:
    """셀의 문단들을 줄바꿈으로 이어 붙인다. (그냥 이으면 CAS 번호 둘이 붙어 버린다.)"""
    cleaned = [c for p in paragraphs if (c := clean_text(p))]
    return "\n".join(cleaned) or None


def _cas_flags(cas_raw: list[str], cas_numbers: list[str]) -> list[str]:
    flags: list[str] = []
    tokens = [t for r in cas_raw for t in _CAS_SPLIT.split(r) if t and t != "-"]
    if tokens and not cas_numbers:
        flags.append("cas_unparsed")
    if any(_EC_LIKE.match(t) for t in tokens):
        flags.append("cas_looks_like_ec")
    if any(not _CAS_FULL.match(t) and not _EC_LIKE.match(t) for t in tokens):
        flags.append("cas_malformed")  # 원문 오기 후보 (고치지 않고 표시만 한다)
    if any(not cas_checksum_valid(c) for c in cas_numbers):
        flags.append("cas_checksum_mismatch")
    return flags


def _build_entry(
    rows: list[list[_Cell]],
    columns: dict[int, str],
    annex: int,
    category: str | None,
    seq: int,
    source: AnnexSource,
    known_marks: set[str],
) -> AnnexEntry:
    first = {columns[c.col]: c for c in rows[0] if c.col in columns}
    name_cell = first["name"]
    name_raw = "\n".join(name_cell.paragraphs)
    name_lines: list[str] = []
    marks: list[str] = []
    is_new = False
    for line in name_cell.paragraphs:
        stripped, line_marks, line_new = _strip_name(clean_text(line) or "", known_marks)
        marks += line_marks
        is_new = is_new or line_new
        if stripped:
            name_lines.append(stripped)
    name = name_lines[0] if name_lines else ""

    cas_raw: list[str] = []
    chem: list[str] = []
    for row in rows:
        for cell in row:
            field = columns.get(cell.col)
            if field == "cas" and (text := _join(cell.paragraphs)):
                cas_raw.extend(text.split("\n"))
            elif field == "chem" and (text := _join(cell.paragraphs)):
                chem.append(text)
    cas_numbers = parse_cas_numbers("\n".join(cas_raw))

    flags = _cas_flags(cas_raw, cas_numbers)
    if len(name_lines) > 1:
        flags.append("name_multiline")
    if name_cell.row_span != len(rows):
        flags.append("span_mismatch")
    if not name:
        flags.append("name_empty")
    if any(c.has_equation for row in rows for c in row):
        flags.append("equation_text")  # 수식에서 읽은 글자가 섞여 있다

    limit_raw = _join(first["limit"].paragraphs) if "limit" in first else None
    percent = _SIMPLE_PERCENT.match(limit_raw.replace(" ", "")) if limit_raw else None
    table_label = f"별표 {annex}" + (f" {category}" if category else "")
    return AnnexEntry(
        id=f"a{annex}-{category or 'all'}-{seq:04d}",
        source_id=f"{source.notice_no} {table_label} #{seq}",
        annex=annex,
        category=category,
        seq=seq,
        name_raw=name_raw,
        name=name,
        name_lines=name_lines,
        footnote_marks=marks,
        is_new=is_new,
        limit_raw=limit_raw,
        limit_percent=float(percent.group(1)) if percent else None,
        note_raw=_join(first["note"].paragraphs) if "note" in first else None,
        cas_raw=cas_raw,
        cas_numbers=cas_numbers,
        chemical_names=chem,
        flags=flags,
    )


def _entries(
    table_rows: list[list[_Cell]],
    annex: int,
    category: str | None,
    source: AnnexSource,
    known_marks: set[str],
) -> list[AnnexEntry]:
    columns = _column_map(table_rows[0])
    name_col = next(col for col, field in columns.items() if field == "name")
    groups: list[list[list[_Cell]]] = []
    for row in table_rows[1:]:
        if any(c.col == name_col for c in row):
            groups.append([row])
        elif groups:
            groups[-1].append(row)
        else:
            raise ValueError("첫 항목보다 앞에 원료명 없는 행이 있다")
    return [
        _build_entry(rows, columns, annex, category, seq, source, known_marks)
        for seq, rows in enumerate(groups, start=1)
    ]


def _category(heading: str | None) -> str | None:
    if heading is None:
        return None
    key = re.sub(r"\s+|성분|\*", "", heading)
    return CATEGORY_BY_HEADING.get(key)


def _split_notes(notes: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """유의사항에서 염류·에스텔류 정의와 각주 내용을 뽑는다."""
    definitions: dict[str, str] = {}
    footnotes: dict[str, str] = {}
    for note in notes:
        body = re.sub(r"^\d+\.\s*", "", note)
        for term in DEFINITION_TERMS:
            if body.startswith(term):
                definitions[term] = note
        if m := _FOOTNOTE_NOTE.match(note):
            footnotes[m.group(1)] = m.group(2)
    return definitions, footnotes


class _RawTable(BaseModel):
    rows: list[list[_Cell]]
    heading: str | None
    notes: list[str] = Field(default_factory=list)


def parse_annex(path: Path, annex: int, source: AnnexSource) -> list[AnnexTable]:
    """별표 HWPX 파일 하나를 표 단위로 파싱한다."""
    raw_tables: list[_RawTable] = []
    pending_heading: str | None = None
    for kind, payload, own_text in _events(path):
        if kind == "table":
            assert isinstance(payload, ET.Element)
            heading = own_text if own_text.startswith(HEADING_PREFIX) else pending_heading
            pending_heading = None
            raw_tables.append(_RawTable(rows=_rows(payload), heading=heading))
        else:
            text = str(payload)
            if text.startswith(HEADING_PREFIX):
                pending_heading = text
            elif raw_tables:
                raw_tables[-1].notes.append(text)

    tables: list[AnnexTable] = []
    for raw in raw_tables:
        category = _category(raw.heading) if annex == 2 else None
        if annex == 2 and category is None:
            raise ValueError(f"별표 2 표의 구분을 알 수 없다: {raw.heading!r}")
        definitions, footnotes = _split_notes(raw.notes)
        entries = _entries(raw.rows, annex, category, source, set(footnotes))
        tables.append(
            AnnexTable(
                annex=annex,
                category=category,
                heading=raw.heading,
                entries=entries,
                notes=raw.notes,
                definitions=definitions,
                footnotes=footnotes,
            )
        )
    return tables
