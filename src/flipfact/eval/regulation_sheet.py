"""별표 파싱 정확도 대조 시트(CSV) 만들기.

사람이 PDF 원문과 한 항목씩 맞춰 보는 시트다. 판정·오류 유형·메모 열은 비워 둔다.
엑셀에서 한글이 깨지지 않도록 이 시트만 BOM이 붙은 UTF-8(utf-8-sig)로 저장한다.
"""

import csv
import re
import unicodedata
from collections.abc import Sequence
from pathlib import Path

from flipfact.ingest.annex_parser import AnnexEntry

COLUMNS = (
    "항목 id",
    "별표",
    "분류",
    "PDF 쪽수",
    "원문 이름",
    "파싱된 이름",
    "한도",
    "비고",
    "CAS",
    "화학물질명",
    "판정(O/X)",
    "오류 유형",
    "메모",
)
ERROR_CODES = {
    "NAME": "이름",
    "LIMIT": "한도",
    "CONDITION": "비고·단서",
    "CAS": "CAS 번호",
    "SPLIT": "행 분리·병합",
    "MISSING": "누락",
    "OTHER": "그 밖",
}
NEEDLE_LENGTH = 12  # PDF 쪽 찾기에 쓰는 이름 앞부분 글자 수
LIST_SEPARATOR = " ; "


def _squash(text: str) -> str:
    """PDF 텍스트는 줄바꿈·공백이 제멋대로라서 공백을 모두 없애고 비교한다."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def find_pdf_pages(entry: AnnexEntry, page_texts: Sequence[str]) -> str:
    """항목이 있는 PDF 쪽(1부터)을 찾는다. 확신이 없으면 후보를 모두 적고, 못 찾으면 안내한다."""
    squashed = [_squash(t) for t in page_texts]
    needle = _squash(entry.name)[:NEEDLE_LENGTH]
    cas = entry.cas_numbers[0] if entry.cas_numbers else None
    by_name = [i for i, t in enumerate(squashed, start=1) if needle and needle in t]
    if len(by_name) > 1 and cas:
        narrowed = [i for i in by_name if cas in squashed[i - 1]]
        by_name = narrowed or by_name
    if by_name:
        pages = by_name
        mark = "" if len(pages) == 1 else " (후보)"
    elif cas:
        pages = [i for i, t in enumerate(squashed, start=1) if cas in t]
        mark = " (CAS로 찾음)"
    else:
        return "찾지 못함"
    if not pages:
        return "찾지 못함"
    return "/".join(str(p) for p in pages) + mark


def _parsed_name(entry: AnnexEntry) -> str:
    """파싱된 이름. 각주 표시와 (신설)이 어떻게 분리되었는지 보이도록 꼬리표를 붙인다."""
    text = " | ".join(entry.name_lines) if entry.name_lines else entry.name
    tags = [f"[각주 {m})]" for m in entry.footnote_marks] + (["[신설]"] if entry.is_new else [])
    return f"{text} {' '.join(tags)}".strip()


def hwpx_cells(e: AnnexEntry) -> dict[str, str]:
    """HWPX 파싱 결과를 시트 칸으로. CAS는 원문 오기가 보이도록 원문 값 그대로 보여준다."""
    return {
        "항목 id": e.id,
        "별표": str(e.annex),
        "분류": e.category or "(없음)",
        "원문 이름": e.name_raw.replace("\n", " | "),
        "파싱된 이름": _parsed_name(e),
        "한도": e.limit_raw.replace("\n", " | ") if e.limit_raw else "",
        "비고": e.note_raw.replace("\n", " | ") if e.note_raw else "",
        "CAS": LIST_SEPARATOR.join(e.cas_raw),
        "화학물질명": LIST_SEPARATOR.join(e.chemical_names),
    }


def build_sheet_rows(
    entries: Sequence[AnnexEntry], pdf_pages: dict[int, Sequence[str]]
) -> list[dict[str, str]]:
    """`pdf_pages`: 별표 번호 → 그 PDF의 쪽별 텍스트."""
    return [
        {
            **hwpx_cells(e),
            "PDF 쪽수": find_pdf_pages(e, pdf_pages[e.annex]),
            "판정(O/X)": "",
            "오류 유형": "",
            "메모": "",
        }
        for e in entries
    ]


def write_sheet(
    rows: Sequence[dict[str, str]], path: Path, columns: Sequence[str] = COLUMNS
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def read_pdf_pages(path: Path) -> list[str]:
    """PDF의 쪽별 텍스트. (사람 대조용 쪽수를 찾는 데만 쓴다. 구조 파싱에는 쓰지 않는다.)"""
    from pypdf import PdfReader

    return [page.extract_text() or "" for page in PdfReader(str(path)).pages]
