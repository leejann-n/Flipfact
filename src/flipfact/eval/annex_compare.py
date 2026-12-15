"""HWPX 파서 결과와 PDF 추출기 결과를 필드별로 대조한다. (ADR-007)

정규화 규칙 (두 쪽에 똑같이 적용한다):
- NFKC 정규화 후 모든 공백·줄바꿈을 없앤다. (PDF는 줄바꿈과 글자 사이 공백이 제멋대로다.)
- CAS 칸은 여기에 더해 구분 기호(`/`, `,`, `;`)를 없앤다. 구분 기호는 값이 아니라 표기다.
- 이름은 각주 표시(`1)`)와 `(신설)`까지 포함한 **원문 대 원문**으로 비교한다.
  (떼어 내는 규칙을 비교기에 따로 넣지 않으려는 것이다.)

쪽 경계 규칙: PDF에서 병합된 원료명 칸이 쪽을 넘어 잘리면 한 항목이 둘 이상으로 쪼개져 나온다.
HWPX 항목 1개가 PDF 항목 2개 이상과 어긋났을 때, (1) 둘째부터는 이어지는 표의 첫 행에서 시작했고
(2) 쪽 번호가 하나씩 이어지며 (3) 이어 붙인 값이 모든 필드에서 HWPX와 같으면 일치로 본다.
하나라도 어긋나면 합치지 않고 사람이 본다. (경계 밖의 분리·병합 오류는 그대로 불일치다.)

항목 정렬: 문서 순서대로 이름의 서열 정렬(difflib)을 한다. 같은 개수로 어긋난 구간은 위치로
짝지어 필드 불일치로 보고, 개수가 다른 구간은 어느 쪽에서 합쳐지거나 쪼개졌는지 알 수 없으므로
짝짓지 않고 한쪽에만 있는 항목으로 둔다. (사람이 본다.)
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from difflib import SequenceMatcher
from typing import Literal

from pydantic import BaseModel, Field

from flipfact.ingest.annex_parser import AnnexEntry
from flipfact.ingest.annex_pdf import PdfEntry

FIELDS = ("name", "limit", "note", "cas", "chem")
FIELD_LABELS = {"name": "이름", "limit": "한도", "note": "비고", "cas": "CAS", "chem": "화학물질명"}
_CAS_SEPARATORS = re.compile(r"[/,;]")

Status = Literal["match", "field_diff", "hwpx_only", "pdf_only"]


class FieldDiff(BaseModel):
    field: str
    hwpx: str
    pdf: str


class Pair(BaseModel):
    annex: int
    status: Status
    hwpx_id: str | None = None
    pdf_seq: int | None = None
    pdf_seqs: list[int] = Field(default_factory=list)  # 쪽 경계 규칙으로 합친 PDF 항목들
    boundary_merged: bool = False
    pdf_page: int | None = None
    hwpx_category: str | None = None
    diffs: list[FieldDiff] = Field(default_factory=list)


class Summary(BaseModel):
    hwpx_total: int
    pdf_total: int
    matched: int  # 모든 필드가 같은 항목 (쪽 경계 규칙으로 일치한 항목 포함)
    boundary_merged: int  # 그중 쪽 경계 규칙으로 일치한 항목
    field_diff: int
    hwpx_only: int
    pdf_only: int
    field_mismatch_counts: dict[str, int]  # 필드별 불일치 항목 수

    @property
    def match_rate(self) -> float:
        return self.matched / self.hwpx_total

    @property
    def needs_review(self) -> int:
        return self.field_diff + self.hwpx_only + self.pdf_only


def normalize(text: str | None) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def _normalize_cas(text: str) -> str:
    return _CAS_SEPARATORS.sub("", normalize(text))


def _hwpx_fields(e: AnnexEntry) -> dict[str, str]:
    return {
        "name": e.name_raw,
        "limit": e.limit_raw or "",
        "note": e.note_raw or "",
        "cas": "".join(e.cas_raw),
        "chem": "".join(e.chemical_names),
    }


def _pdf_fields(e: PdfEntry) -> dict[str, str]:
    return {
        "name": e.name,
        "limit": e.limit,
        "note": e.note,
        "cas": "".join(e.cas),
        "chem": "".join(e.chem),
    }


def _same(field: str, hwpx: str, pdf: str) -> bool:
    if field == "cas":
        return _normalize_cas(hwpx) == _normalize_cas(pdf)
    return normalize(hwpx) == normalize(pdf)


def _display(text: str) -> str:
    return re.sub(r"\s*\n\s*", " | ", text.strip())


Block = tuple[list[int], list[int]]


def _align(a: Sequence[str], b: Sequence[str]) -> list[Block]:
    """짝지어진 항목은 ([i], [j]), 짝짓지 못한 구간은 (HWPX 인덱스들, PDF 인덱스들)로 돌려준다."""
    blocks: list[Block] = []
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            blocks += [([i], [j]) for i, j in zip(range(i1, i2), range(j1, j2), strict=True)]
        else:
            blocks.append((list(range(i1, i2)), list(range(j1, j2))))
    return blocks


def compare_annex(
    hwpx: Sequence[AnnexEntry],
    pdf: Sequence[PdfEntry],
    annex: int,
    merge_page_splits: bool = True,
) -> list[Pair]:
    """한 별표의 두 추출 결과를 문서 순서대로 짝짓고 필드별로 비교한다."""
    result: list[Pair] = []
    keys_a = [normalize(e.name_raw) for e in hwpx]
    keys_b = [normalize(e.name) for e in pdf]
    for is_, js in _align(keys_a, keys_b):
        if len(is_) == 1 and len(js) == 1:
            result.append(compare_entries(hwpx[is_[0]], pdf[js[0]], annex))
        elif merge_page_splits and (merged := _try_page_split(hwpx, pdf, is_, js, annex)):
            result.append(merged)
        else:
            result += [_one_sided(hwpx[i], annex) for i in is_]
            result += [_pdf_only(pdf[j], annex) for j in js]
    return result


def merge_pdf_parts(parts: Sequence[PdfEntry], annex: int) -> PdfEntry:
    """쪽 경계에서 쪼개진 PDF 항목들을 이어 붙인 하나의 항목으로 만든다. (시트 표시에도 쓴다)"""
    return PdfEntry(
        annex=annex,
        seq=parts[0].seq,
        page=parts[0].page,
        name="".join(p.name for p in parts),
        limit="".join(p.limit for p in parts),
        note="".join(p.note for p in parts),
        cas=[c for p in parts for c in p.cas],
        chem=[c for p in parts for c in p.chem],
    )


def _one_sided(e: AnnexEntry, annex: int) -> Pair:
    return Pair(annex=annex, status="hwpx_only", hwpx_id=e.id, hwpx_category=e.category)


def _pdf_only(e: PdfEntry, annex: int) -> Pair:
    return Pair(annex=annex, status="pdf_only", pdf_seq=e.seq, pdf_page=e.page)


def _try_page_split(
    hwpx: Sequence[AnnexEntry],
    pdf: Sequence[PdfEntry],
    is_: list[int],
    js: list[int],
    annex: int,
) -> Pair | None:
    """HWPX 항목 1개가 쪽 경계에서 둘 이상으로 쪼개진 PDF 항목들과 같은지 확인한다."""
    if len(is_) != 1 or len(js) < 2:
        return None
    parts = [pdf[j] for j in js]
    follows_page_break = all(
        later.starts_at_page_top and later.page == earlier.page + 1
        for earlier, later in zip(parts, parts[1:], strict=False)
    )
    if not follows_page_break:
        return None
    merged = merge_pdf_parts(parts, annex)
    pair = compare_entries(hwpx[is_[0]], merged, annex)
    if pair.status != "match":
        return None
    return pair.model_copy(update={"boundary_merged": True, "pdf_seqs": [p.seq for p in parts]})


def compare_entries(h: AnnexEntry, p: PdfEntry, annex: int) -> Pair:
    left, right = _hwpx_fields(h), _pdf_fields(p)
    diffs = [
        FieldDiff(field=f, hwpx=_display(left[f]), pdf=_display(right[f]))
        for f in FIELDS
        if not _same(f, left[f], right[f])
    ]
    return Pair(
        annex=annex,
        status="field_diff" if diffs else "match",
        hwpx_id=h.id,
        pdf_seq=p.seq,
        pdf_page=p.page,
        hwpx_category=h.category,
        diffs=diffs,
    )


def summarize(pairs: Sequence[Pair], hwpx_total: int, pdf_total: int) -> Summary:
    status = Counter(p.status for p in pairs)
    field_counts = Counter(d.field for p in pairs for d in p.diffs)
    return Summary(
        hwpx_total=hwpx_total,
        pdf_total=pdf_total,
        matched=status["match"],
        boundary_merged=sum(p.boundary_merged for p in pairs),
        field_diff=status["field_diff"],
        hwpx_only=status["hwpx_only"],
        pdf_only=status["pdf_only"],
        field_mismatch_counts={f: field_counts[f] for f in FIELDS},
    )
