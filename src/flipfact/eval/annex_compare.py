"""HWPX 파서 결과와 PDF 추출기 결과를 필드별로 대조한다. (ADR-007)

정규화 규칙 (두 쪽에 똑같이 적용한다):
- NFKC 정규화 후 모든 공백·줄바꿈을 없앤다. (PDF는 줄바꿈과 글자 사이 공백이 제멋대로다.)
- CAS 칸은 여기에 더해 구분 기호(`/`, `,`, `;`)를 없앤다. 구분 기호는 값이 아니라 표기다.
- 이름은 각주 표시(`1)`)와 `(신설)`까지 포함한 **원문 대 원문**으로 비교한다.
  (떼어 내는 규칙을 비교기에 따로 넣지 않으려는 것이다.)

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
    pdf_page: int | None = None
    hwpx_category: str | None = None
    diffs: list[FieldDiff] = Field(default_factory=list)


class Summary(BaseModel):
    hwpx_total: int
    pdf_total: int
    matched: int  # 모든 필드가 같은 항목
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


def _align(a: Sequence[str], b: Sequence[str]) -> list[tuple[int | None, int | None]]:
    pairs: list[tuple[int | None, int | None]] = []
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            pairs += list(zip(range(i1, i2), range(j1, j2), strict=True))
        else:
            pairs += [(i, None) for i in range(i1, i2)] + [(None, j) for j in range(j1, j2)]
    return pairs


def compare_annex(hwpx: Sequence[AnnexEntry], pdf: Sequence[PdfEntry], annex: int) -> list[Pair]:
    """한 별표의 두 추출 결과를 문서 순서대로 짝짓고 필드별로 비교한다."""
    result: list[Pair] = []
    keys_a = [normalize(e.name_raw) for e in hwpx]
    keys_b = [normalize(e.name) for e in pdf]
    for i, j in _align(keys_a, keys_b):
        if i is None and j is not None:
            result.append(
                Pair(annex=annex, status="pdf_only", pdf_seq=pdf[j].seq, pdf_page=pdf[j].page)
            )
        elif j is None and i is not None:
            result.append(
                Pair(
                    annex=annex,
                    status="hwpx_only",
                    hwpx_id=hwpx[i].id,
                    hwpx_category=hwpx[i].category,
                )
            )
        elif i is not None and j is not None:
            result.append(_compare_pair(hwpx[i], pdf[j], annex))
    return result


def _compare_pair(h: AnnexEntry, p: PdfEntry, annex: int) -> Pair:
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
        field_diff=status["field_diff"],
        hwpx_only=status["hwpx_only"],
        pdf_only=status["pdf_only"],
        field_mismatch_counts={f: field_counts[f] for f in FIELDS},
    )
