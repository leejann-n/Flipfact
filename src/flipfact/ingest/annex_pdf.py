"""별표 1·2 PDF에서 항목을 추출하는 두 번째 추출기. (ADR-007)

HWPX 파서(`annex_parser.py`)와 **독립**이다. 그쪽의 코드와 결과를 가져다 쓰지 않는다.
HWPX 파서는 XML의 표 구조를 읽고, 이 추출기는 PDF에 그려진 표의 선과 좌표를 읽는다.
그래서 한쪽의 구조 해석 실수가 다른 쪽에 같은 모양으로 나타나지 않는다.

PDF 레이아웃에서 확인한 규칙 (규칙을 바꿀 때는 PDF 레이아웃만 근거로 삼고 이유를 기록한다):
- 쪽마다 머리글 행이 반복된다. 첫 행은 머리글이라 건너뛴다.
- 표의 위쪽 좌표가 그 PDF의 최빈값이면 이전 쪽에서 이어지는 표이고, 다르면 소제목 아래 새 표다.
- 병합된 원료명 칸은 둘째 행부터 `None`이다. 쪽을 넘어 이어지는 표의 첫 행은 `''`로 나온다.
  원료명이 비고 CAS가 있으면 같은 항목의 이어지는 행이다.
- 쪽을 넘어 칸이 잘리면 나머지 글자가 다음 쪽 첫 행에 CAS 없이 조각으로 나온다.
  그 조각은 이전 행의 같은 칸 끝에 이어 붙인다.
- 병합된 원료명 칸이 쪽을 넘어 잘리면 나머지 글자가 다음 쪽 첫 행에 CAS와 함께 나온다.
  이 모양은 새 항목의 첫 행과 레이아웃만으로는 구분되지 않는다. 그래서 항목으로 나누되
  "쪽 맨 위에서 시작함"(`starts_at_page_top`)을 표시해 두고, 이어 붙일지는 비교 단계에서
  다른 추출기의 결과와 맞는지로 판단한다. (ADR-007, 쪽 경계 규칙)
"""

import re
import unicodedata
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, Field

from flipfact.config import PDF_TABLE_TOP_TOLERANCE_PT

HEADER_NAME = "원료명"
COLUMNS_BY_WIDTH = {
    3: ("name", "cas", "chem"),  # 별표 1
    5: ("name", "limit", "note", "cas", "chem"),  # 별표 2
}


class PdfTable(BaseModel):
    page: int  # 1부터
    continues_previous: bool  # 이전 쪽에서 이어지는 표인가
    rows: list[list[str | None]]


class PdfEntry(BaseModel):
    annex: int
    seq: int
    page: int  # 항목이 시작한 쪽
    starts_at_page_top: bool = (
        False  # 이어지는 표의 첫 행에서 시작했다 (잘린 항목의 나머지일 수 있다)
    )
    name: str
    limit: str = ""
    note: str = ""
    cas: list[str] = Field(default_factory=list)  # 행마다 한 칸씩
    chem: list[str] = Field(default_factory=list)
    anomalies: list[str] = Field(default_factory=list)  # 규칙에 맞지 않는 행이 있었다는 표시


def read_pdf_tables(path: Path) -> list[PdfTable]:
    """PDF의 표를 쪽 순서로 읽는다. 표의 선을 따라 칸을 나눈다."""
    import pdfplumber

    found: list[tuple[int, float, list[list[str | None]]]] = []
    with pdfplumber.open(path) as pdf:
        for number, page in enumerate(pdf.pages, start=1):
            for table in page.find_tables():
                found.append((number, table.bbox[1], table.extract()))
    if not found:
        raise ValueError(f"표를 찾지 못했다: {path.name}")
    modal_top = Counter(round(top) for _, top, _ in found).most_common(1)[0][0]
    return [
        PdfTable(
            page=number,
            continues_previous=number > 1 and abs(top - modal_top) <= PDF_TABLE_TOP_TOLERANCE_PT,
            rows=rows,
        )
        for number, top, rows in found
    ]


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def _columns(table: PdfTable) -> tuple[str, ...]:
    width = len(table.rows[0])
    if width not in COLUMNS_BY_WIDTH:
        raise ValueError(f"쪽 {table.page}: 지원하지 않는 열 개수 {width}")
    return COLUMNS_BY_WIDTH[width]


class _Builder:
    def __init__(self, annex: int) -> None:
        self.annex = annex
        self.entries: list[PdfEntry] = []

    @property
    def current(self) -> PdfEntry | None:
        return self.entries[-1] if self.entries else None

    def start(self, page: int, cells: dict[str, str], at_page_top: bool = False) -> None:
        entry = PdfEntry(
            annex=self.annex,
            seq=len(self.entries) + 1,
            page=page,
            starts_at_page_top=at_page_top,
            name=cells["name"],
            limit=cells.get("limit", ""),
            note=cells.get("note", ""),
        )
        self._add_row(entry, cells)
        self.entries.append(entry)

    @staticmethod
    def _add_row(entry: PdfEntry, cells: dict[str, str]) -> None:
        if cells.get("cas"):
            entry.cas.append(cells["cas"])
        if cells.get("chem"):
            entry.chem.append(cells["chem"])

    def continue_row(self, cells: dict[str, str]) -> None:
        """같은 항목의 이어지는 행: 원료명 없이 CAS가 있다."""
        entry = self._require()
        entry.limit += cells.get("limit", "")
        entry.note += cells.get("note", "")
        self._add_row(entry, cells)

    def fragment(self, cells: dict[str, str]) -> None:
        """쪽을 넘어 잘린 칸의 나머지 글자. 이전 행의 같은 칸 끝에 이어 붙인다."""
        entry = self._require()
        entry.name += cells.get("name", "")
        entry.limit += cells.get("limit", "")
        entry.note += cells.get("note", "")
        if cells.get("chem"):
            if entry.chem:
                entry.chem[-1] += cells["chem"]
            else:
                entry.chem.append(cells["chem"])

    def _require(self) -> PdfEntry:
        if self.current is None:
            raise ValueError("첫 항목보다 앞에 이어지는 행이 있다")
        return self.current


def build_pdf_entries(tables: list[PdfTable], annex: int) -> list[PdfEntry]:
    """표의 행들을 항목으로 묶는다. 같은 별표의 표를 쪽 순서대로 넘겨야 한다."""
    builder = _Builder(annex)
    for table in tables:
        columns = _columns(table)
        header, *rows = table.rows
        if _squash(header[0] or "") != HEADER_NAME:
            raise ValueError(f"쪽 {table.page}: 표 첫 행이 머리글이 아니다: {header!r}")
        for index, row in enumerate(rows):
            cells = {col: (cell or "").strip() for col, cell in zip(columns, row, strict=True)}
            at_page_top = index == 0 and table.continues_previous
            _classify(builder, table.page, cells, at_page_top)
    return builder.entries


def _classify(builder: _Builder, page: int, cells: dict[str, str], at_page_top: bool) -> None:
    others = [v for k, v in cells.items() if k != "name"]
    if cells["name"]:
        if at_page_top and not any(others):
            builder.fragment(cells)  # 이전 쪽 마지막 행의 원료명 나머지
        else:
            builder.start(page, cells, at_page_top)
    elif cells.get("cas"):
        builder.continue_row(cells)
    elif at_page_top:
        builder.fragment(cells)
    elif any(others):
        builder.continue_row(cells)
        if builder.current:
            builder.current.anomalies.append(f"쪽 {page}: CAS 없는 이어지는 행")


def extract_annex_entries(path: Path, annex: int) -> list[PdfEntry]:
    return build_pdf_entries(read_pdf_tables(path), annex)
