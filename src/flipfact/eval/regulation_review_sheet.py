"""이중 대조 사람 확인 시트(CSV) 만들기. (ADR-007)

사람이 볼 항목은 세 가지 구분이다.
- 불일치: 두 추출기가 다른 항목 전부
- 경계 규칙 검증: 쪽 경계 규칙으로 일치 처리된 항목 중 시드 고정 표본 (규칙이 맞는지 확인)
- 일치 표본: 두 추출기가 일치한 항목 중 시드 고정 표본 (같은 오류를 낼 가능성 점검)

"판정(O/X)"은 **HWPX 파서의 값이 PDF 원문(화면에 보이는 모습)과 같은가**를 뜻한다.
판정을 적은 쪽은 "판정자" 열에 적는다. (사람 / LLM. LLM이 판정할 때는 근거 이미지를 보관한다)
판정이 애매하면 "보류"로 남기고 사람이 직접 본다.
"""

import re
from collections.abc import Mapping, Sequence

from flipfact.eval.annex_compare import (
    FIELD_LABELS,
    Pair,
    compare_entries,
    merge_pdf_parts,
)
from flipfact.eval.regulation_sample import BOUNDARY_STRATUM
from flipfact.eval.regulation_sheet import LIST_SEPARATOR, hwpx_cells
from flipfact.ingest.annex_parser import AnnexEntry
from flipfact.ingest.annex_pdf import PdfEntry

REVIEW_COLUMNS = (
    "항목 id",
    "별표",
    "분류",
    "구분",
    "불일치 필드",
    "PDF 쪽수",
    "원문 이름",
    "파싱된 이름",
    "한도",
    "비고",
    "CAS",
    "화학물질명",
    "PDF 추출: 이름",
    "PDF 추출: 한도",
    "PDF 추출: 비고",
    "PDF 추출: CAS",
    "PDF 추출: 화학물질명",
    "판정(O/X)",
    "판정자",
    "오류 유형",
    "원인",
    "메모",
)
KIND_MISMATCH = "불일치"
KIND_BOUNDARY = BOUNDARY_STRATUM
KIND_AGREED = "일치 표본"
BLOCK_LABEL = "항목 분리(쪽 경계)"
ONE_SIDED_LABEL = "짝 없음"
CAUSE_CODES = ("HWPX 오류", "PDF 추출기 오류", "정규화 차이", "원문 오기", "해당 없음")


def _flat(text: str) -> str:
    return re.sub(r"\s*\n\s*", " ", text.strip())


def _pdf_cells(e: PdfEntry) -> dict[str, str]:
    return {
        "PDF 추출: 이름": _flat(e.name),
        "PDF 추출: 한도": _flat(e.limit),
        "PDF 추출: 비고": _flat(e.note),
        "PDF 추출: CAS": LIST_SEPARATOR.join(_flat(c) for c in e.cas),
        "PDF 추출: 화학물질명": LIST_SEPARATOR.join(_flat(c) for c in e.chem),
    }


def _pages(parts: Sequence[PdfEntry]) -> str:
    pages = sorted({p.page for p in parts})
    return str(pages[0]) if len(pages) == 1 else f"{pages[0]}-{pages[-1]}"


def _blank(kind: str, mismatch_fields: str = "") -> dict[str, str]:
    return {
        "구분": kind,
        "불일치 필드": mismatch_fields,
        "판정(O/X)": "",
        "판정자": "",
        "오류 유형": "",
        "원인": "",
        "메모": "",
    }


def _row(
    hwpx: AnnexEntry | None, pdf_parts: Sequence[PdfEntry], kind: str, fields: str, annex: int
) -> dict[str, str]:
    row = {c: "" for c in REVIEW_COLUMNS}
    if hwpx is not None:
        row.update(hwpx_cells(hwpx))
    else:
        row.update({"항목 id": f"pdf-a{annex}-{pdf_parts[0].seq:04d}", "별표": str(annex)})
    if pdf_parts:
        merged = merge_pdf_parts(pdf_parts, annex) if len(pdf_parts) > 1 else pdf_parts[0]
        row.update(_pdf_cells(merged))
        row["PDF 쪽수"] = _pages(pdf_parts)
    row.update(_blank(kind, fields))
    return row


def _mismatch_fields(hwpx: AnnexEntry, parts: Sequence[PdfEntry], annex: int) -> str:
    """HWPX 항목 1개와 쪼개진 PDF 조각들을 이어 붙였을 때 남는 필드 차이."""
    merged = merge_pdf_parts(parts, annex)
    diffs = compare_entries(hwpx, merged, annex).diffs
    labels = [FIELD_LABELS[d.field] for d in diffs]
    return ", ".join([BLOCK_LABEL, *labels])


def _blocks(pairs: Sequence[Pair]) -> list[list[Pair]]:
    """짝 없는 항목(HWPX만, PDF만)이 이어진 구간을 하나로 묶는다."""
    blocks: list[list[Pair]] = []
    for pair in pairs:
        one_sided = pair.status in ("hwpx_only", "pdf_only")
        if one_sided and blocks and blocks[-1][0].status in ("hwpx_only", "pdf_only"):
            blocks[-1].append(pair)
        else:
            blocks.append([pair])
    return blocks


def _mismatch_rows(
    pairs: Sequence[Pair],
    annex: int,
    hwpx: Mapping[str, AnnexEntry],
    pdf: Mapping[int, PdfEntry],
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for block in _blocks(pairs):
        first = block[0]
        if first.status == "match":
            continue
        if first.status == "field_diff":
            assert first.hwpx_id is not None and first.pdf_seq is not None
            fields = ", ".join(FIELD_LABELS[d.field] for d in first.diffs)
            rows.append(
                _row(hwpx[first.hwpx_id], [pdf[first.pdf_seq]], KIND_MISMATCH, fields, annex)
            )
            continue
        hwpx_entries = [hwpx[p.hwpx_id] for p in block if p.hwpx_id]
        pdf_parts = [pdf[p.pdf_seq] for p in block if p.pdf_seq is not None]
        if len(hwpx_entries) == 1 and len(pdf_parts) >= 2:
            fields = _mismatch_fields(hwpx_entries[0], pdf_parts, annex)
            rows.append(_row(hwpx_entries[0], pdf_parts, KIND_MISMATCH, fields, annex))
        else:  # 모양이 다른 어긋남은 짐작하지 않고 한쪽씩 따로 보여준다
            rows += [_row(h, [], KIND_MISMATCH, ONE_SIDED_LABEL, annex) for h in hwpx_entries]
            rows += [_row(None, [p], KIND_MISMATCH, ONE_SIDED_LABEL, annex) for p in pdf_parts]
    return rows


def build_review_rows(
    pairs_by_annex: Mapping[int, Sequence[Pair]],
    hwpx: Mapping[int, Mapping[str, AnnexEntry]],
    pdf: Mapping[int, Mapping[int, PdfEntry]],
    sample: Mapping[str, Sequence[str]],
) -> list[dict[str, str]]:
    """시트 행을 만든다. 순서: 불일치 -> 경계 규칙 검증 -> 일치 표본(별표 1, 2)."""
    rows: list[dict[str, str]] = []
    for annex in sorted(pairs_by_annex):
        rows += _mismatch_rows(pairs_by_annex[annex], annex, hwpx[annex], pdf[annex])

    by_id: dict[str, tuple[int, Pair]] = {
        p.hwpx_id: (annex, p)
        for annex, pairs in pairs_by_annex.items()
        for p in pairs
        if p.hwpx_id and p.status == "match"
    }
    for stratum, kind in ((BOUNDARY_STRATUM, KIND_BOUNDARY),):
        for item_id in sample.get(stratum, []):
            rows.append(_sampled_row(item_id, by_id, hwpx, pdf, kind))
    for stratum in sorted(k for k in sample if k.startswith("일치 표본")):
        for item_id in sample[stratum]:
            rows.append(_sampled_row(item_id, by_id, hwpx, pdf, KIND_AGREED))
    return rows


def _sampled_row(
    item_id: str,
    by_id: Mapping[str, tuple[int, Pair]],
    hwpx: Mapping[int, Mapping[str, AnnexEntry]],
    pdf: Mapping[int, Mapping[int, PdfEntry]],
    kind: str,
) -> dict[str, str]:
    annex, pair = by_id[item_id]
    seqs = pair.pdf_seqs or ([pair.pdf_seq] if pair.pdf_seq is not None else [])
    parts = [pdf[annex][s] for s in seqs]
    note = "쪽 경계 규칙으로 일치 처리" if pair.boundary_merged else ""
    return _row(hwpx[annex][item_id], parts, kind, note, annex)
