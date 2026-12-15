"""별표 1·2를 두 추출기로 읽어 전체 비교를 돌린다. (ADR-007)

시트 생성 스크립트와 지표 계산 스크립트가 같은 비교 결과를 쓰도록 한곳에 둔다.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from flipfact.eval.annex_compare import Pair, compare_annex
from flipfact.ingest.annex_parser import AnnexEntry
from flipfact.ingest.annex_pdf import PdfEntry, extract_annex_entries
from flipfact.ingest.manifest import read_manifest, verify_manifest
from flipfact.ingest.pipeline import latest_snapshot, load_annex_tables


@dataclass(frozen=True)
class ComparisonRun:
    hwpx: dict[int, dict[str, AnnexEntry]]
    pdf: dict[int, dict[int, PdfEntry]]
    pairs: dict[int, list[Pair]]
    pairs_before_rule: dict[int, list[Pair]]  # 쪽 경계 규칙 적용 전

    def agreed_ids(self, annex: int) -> list[str]:
        """두 추출기가 일치한 항목(쪽 경계 규칙으로 일치한 것은 제외)."""
        return [
            p.hwpx_id
            for p in self.pairs[annex]
            if p.status == "match" and not p.boundary_merged and p.hwpx_id
        ]

    def boundary_ids(self) -> list[str]:
        return [
            p.hwpx_id for ps in self.pairs.values() for p in ps if p.boundary_merged and p.hwpx_id
        ]


def run_comparison(raw_dir: Path, manifest_path: Path) -> ComparisonRun:
    manifest = read_manifest(manifest_path)
    report = verify_manifest(raw_dir, manifest)
    if not report.ok:
        raise ValueError(f"원본이 매니페스트와 다르다: {report.missing + report.changed}")
    snapshot = latest_snapshot(manifest)
    tables, _ = load_annex_tables(raw_dir, manifest, snapshot)
    hwpx: dict[int, dict[str, AnnexEntry]] = {}
    pdf: dict[int, dict[int, PdfEntry]] = {}
    pairs: dict[int, list[Pair]] = {}
    before: dict[int, list[Pair]] = {}
    for annex in (1, 2):
        hwpx_list = [e for t in tables if t.annex == annex for e in t.entries]
        path = next(
            raw_dir / r.path
            for r in manifest
            if re.match(rf"^regulation/{snapshot}/\[별표 {annex}\].*\.pdf$", r.path)
        )
        pdf_list = extract_annex_entries(path, annex)
        hwpx[annex] = {e.id: e for e in hwpx_list}
        pdf[annex] = {e.seq: e for e in pdf_list}
        pairs[annex] = compare_annex(hwpx_list, pdf_list, annex)
        before[annex] = compare_annex(hwpx_list, pdf_list, annex, merge_page_splits=False)
    return ComparisonRun(hwpx, pdf, pairs, before)
