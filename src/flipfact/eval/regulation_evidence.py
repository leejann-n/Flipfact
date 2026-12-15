"""사람(또는 LLM) 판정의 근거가 되는 PDF 쪽 이미지를 항목 단위로 잘라 저장한다. (ADR-007)

PDF 텍스트 추출은 두 번째 추출기와 같은 정보라 독립적인 확인이 되지 않는다.
그래서 판정은 **쪽을 이미지로 그려서** 눈으로 본 내용을 근거로 하고, 그 이미지를 보관해
나중에 감사할 수 있게 한다.

항목의 위치는 PDF 표의 행 구조로 찾는다. 병합된 원료명 칸은 둘째 행부터 비어 있으므로,
원료명이 적힌 행에서 시작해 다음에 원료명이 적힌 행 직전까지가 한 항목이다.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from flipfact.config import EVIDENCE_IMAGE_DPI, EVIDENCE_MARGIN_PT, EVIDENCE_NAME_PREFIX_LENGTH

CAS_PATTERN = re.compile(r"\d{2,7}-\d{2}-\d")


@dataclass(frozen=True)
class RowSpan:
    """한 쪽의 표에서 항목이 차지하는 행 범위 [start, end] (둘 다 포함)."""

    start: int
    end: int


def _squash(text: str | None) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def extract_cas(text: str) -> list[str]:
    """시트 칸 문자열에서 CAS처럼 생긴 값을 모두 뽑는다. (원문 오기도 찾을 수 있게 느슨하게)"""
    return CAS_PATTERN.findall(unicodedata.normalize("NFKC", text))


def _entry_ends(rows: Sequence[Sequence[str | None]], start: int) -> int:
    """`start` 행에서 시작한 항목의 마지막 행. 다음에 원료명이 적힌 행 직전까지다."""
    for index in range(start + 1, len(rows)):
        if _squash(rows[index][0]):
            return index - 1
    return len(rows) - 1


def locate_entry(
    rows: Sequence[Sequence[str | None]], name: str, cas: Sequence[str], *, continuation: bool
) -> RowSpan | None:
    """표 행(머리글 포함)에서 항목의 행 범위를 찾는다. 못 찾거나 모호하면 None.

    - `continuation`: 쪽을 넘어 이어지는 뒷부분이면 머리글 다음 첫 행부터 시작한다.
    - 그렇지 않으면 원료명 앞 글자가 맞고, CAS가 있으면 그 행 범위에 CAS가 있는 시작 행을 고른다.
    """
    if continuation:
        if len(rows) < 2:
            return None
        end = len(rows) - 1
        for index in range(2, len(rows)):
            if _squash(rows[index][0]):
                end = index - 1
                break
        return RowSpan(1, end)
    prefix = _squash(name)[:EVIDENCE_NAME_PREFIX_LENGTH]
    found: list[RowSpan] = []
    for index in range(1, len(rows)):
        if not prefix or not _squash(rows[index][0]).startswith(prefix):
            continue
        span = RowSpan(index, _entry_ends(rows, index))
        text = " ".join(
            _squash(cell) for row in rows[span.start : span.end + 1] for cell in row if cell
        )
        if not cas or any(_squash(c) in text for c in cas):
            found.append(span)
    return found[0] if len(found) == 1 else None


def tail_of_first_part(
    rows: Sequence[Sequence[str | None]], name: str, cas: Sequence[str]
) -> RowSpan | None:
    """쪽 경계에서 잘린 항목의 앞부분: 시작 행부터 그 쪽 표의 끝까지."""
    span = locate_entry(rows, name, cas, continuation=False)
    return None if span is None else RowSpan(span.start, len(rows) - 1)


def spill_onto_next_page(rows: Sequence[Sequence[str | None]]) -> RowSpan | None:
    """항목이 쪽 끝까지 이어졌을 때, 다음 쪽 표의 앞부분 중 같은 항목에 속하는 행 범위.

    원료명이 빈 행은 같은 항목의 이어지는 행이다. 원료명만 있고 다른 칸이 모두 빈 첫 행은
    잘린 원료명의 나머지이므로 같이 본다. 그 밖에는 이어지지 않는다.
    """
    if len(rows) < 2:
        return None
    first = rows[1]
    fragment = bool(_squash(first[0])) and not any(_squash(c) for c in first[1:])
    if _squash(first[0]) and not fragment:
        return None
    end = 1
    for index in range(2, len(rows)):
        if _squash(rows[index][0]):
            break
        end = index
    return RowSpan(1, end)


def render_entry_image(
    pdf_path: Path, pages: Sequence[int], name: str, cas: Sequence[str], out: Path
) -> list[str]:
    """항목 부분을 잘라 PNG로 저장한다. 문제가 있으면 사유 목록을 돌려준다(성공하면 빈 목록)."""
    import pdfplumber
    from PIL import Image

    pieces = []
    problems: list[str] = []
    with pdfplumber.open(pdf_path) as pdf:

        def add(number: int, table: object, span: RowSpan) -> None:
            page = pdf.pages[number - 1]
            row_boxes = [r.bbox for r in table.rows]  # type: ignore[attr-defined]
            x0, x1 = table.bbox[0], table.bbox[2]  # type: ignore[attr-defined]
            box = (
                x0,
                max(0.0, row_boxes[span.start][1] - EVIDENCE_MARGIN_PT),
                x1,
                min(float(page.height), row_boxes[span.end][3] + EVIDENCE_MARGIN_PT),
            )
            head = page.crop((x0, row_boxes[0][1], x1, row_boxes[0][3]))
            pieces.append(
                (
                    number,
                    head.to_image(resolution=EVIDENCE_IMAGE_DPI).original,
                    page.crop(box).to_image(resolution=EVIDENCE_IMAGE_DPI).original,
                )
            )

        last_span: RowSpan | None = None
        last_rows: Sequence[Sequence[str | None]] = []
        for position, number in enumerate(pages):
            chosen = None
            for table in pdf.pages[number - 1].find_tables():
                rows = table.extract()
                if len(pages) == 1:
                    span = locate_entry(rows, name, cas, continuation=False)
                elif position == 0:
                    span = tail_of_first_part(rows, name, cas)
                else:
                    span = locate_entry(rows, name, cas, continuation=True)
                if span is not None:
                    chosen = (table, span, rows)
                    break
            if chosen is None:
                problems.append(f"쪽 {number}: 항목 위치를 찾지 못함")
                continue
            add(number, chosen[0], chosen[1])
            last_span, last_rows = chosen[1], chosen[2]
        # 항목이 쪽 끝까지 이어지면 다음 쪽의 이어지는 행도 보여준다
        number = pages[-1] if pages else 0
        while not problems and last_span and last_span.end == len(last_rows) - 1:
            number += 1
            if number > len(pdf.pages):
                break
            nxt = pdf.pages[number - 1].find_tables()
            if not nxt:
                break
            rows = nxt[0].extract()
            spill = spill_onto_next_page(rows)
            if spill is None:
                break
            add(number, nxt[0], spill)
            last_span, last_rows = spill, rows
    if problems or not pieces:
        return problems or ["이미지를 만들 조각이 없음"]
    canvas_width = max(body.width for _, _, body in pieces)
    height = sum(h.height + b.height for _, h, b in pieces)
    canvas = Image.new("RGB", (canvas_width, height), "white")
    y = 0
    for _, header_image, body_image in pieces:
        canvas.paste(header_image, (0, y))
        y += header_image.height
        canvas.paste(body_image, (0, y))
        y += body_image.height
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, optimize=True)
    return []
