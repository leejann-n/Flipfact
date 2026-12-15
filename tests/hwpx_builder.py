"""합성 HWPX 파일 빌더. 실제 별표 HWPX와 같은 XML 구조를 만든다. (테스트 전용)"""

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

NS = (
    'xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
    'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'
)


def cell(col: int, row: int, paragraphs: list[str] | str, row_span: int = 1) -> str:
    """`paragraphs`의 각 항목은 문단 하나다. 문단 안의 리스트는 같은 문단의 여러 run이다."""
    items = [paragraphs] if isinstance(paragraphs, str) else paragraphs
    paras = "".join(f"<hp:p><hp:run><hp:t>{escape(text)}</hp:t></hp:run></hp:p>" for text in items)
    return (
        f"<hp:tc><hp:subList>{paras}</hp:subList>"
        f'<hp:cellAddr colAddr="{col}" rowAddr="{row}"/>'
        f'<hp:cellSpan colSpan="1" rowSpan="{row_span}"/></hp:tc>'
    )


def row(*cells: str) -> str:
    return f"<hp:tr>{''.join(cells)}</hp:tr>"


def table(*rows: str) -> str:
    return f"<hp:tbl>{''.join(rows)}</hp:tbl>"


def para(text: str) -> str:
    return f"<hp:p><hp:run><hp:t>{escape(text)}</hp:t></hp:run></hp:p>"


def para_with_table(tbl: str, trailing_text: str = "") -> str:
    tail = f"<hp:t>{escape(trailing_text)}</hp:t>" if trailing_text else ""
    return f"<hp:p><hp:run>{tbl}{tail}</hp:run></hp:p>"


def write_hwpx(path: Path, *body: str) -> Path:
    xml = f'<?xml version="1.0" encoding="UTF-8"?><hs:sec {NS}>{"".join(body)}</hs:sec>'
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Contents/section0.xml", xml)
    return path


ANNEX1_HEADER = row(cell(0, 0, "원료명"), cell(1, 0, "CAS No."), cell(2, 0, "화학물질명"))
ANNEX2_HEADER = row(
    cell(0, 0, "원    료    명"),
    cell(1, 0, "사 용 한 도"),
    cell(2, 0, "비  고"),
    cell(3, 0, "CAS No."),
    cell(4, 0, "화학물질명"),
)
