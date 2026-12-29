"""원본 → 정제 → SQLite 전체 파이프라인.

순서: 매니페스트 검증(다르면 중단) → API 원본 읽기 → 정제 → 별표 파싱 → DB 적재.
"""

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from flipfact.ingest.annex_parser import AnnexSource, AnnexTable, parse_annex
from flipfact.ingest.db import write_database
from flipfact.ingest.ingredients import build_ingredients
from flipfact.ingest.manifest import (
    ANNEX_LAW_NAME,
    ManifestRow,
    read_manifest,
    verify_manifest,
)
from flipfact.ingest.regulation_api import build_regulation_entries

_PAGE_FILE = re.compile(r"^p(\d{4})_n\d+\.json$")


class ManifestMismatchError(RuntimeError):
    """원본 파일이 매니페스트와 다르다. 원본이 바뀌었는지 확인하기 전에는 진행하지 않는다."""


class BuildSummary(BaseModel):
    snapshot: str
    ingredients: int
    regulation_rules: int
    regulation_api_entries: int
    notice_no: str


def load_api_rows(raw_dir: Path, snapshot: str, service_name: str) -> list[dict[str, Any]]:
    """저장된 API 페이지를 쪽 번호 순서로 읽어 행 목록으로 합친다."""
    folder = raw_dir / "data_go_kr" / snapshot / service_name
    pages = sorted(p for p in folder.glob("p*.json") if _PAGE_FILE.match(p.name))
    if not pages:
        raise FileNotFoundError(f"저장된 API 페이지가 없다: {folder}")
    rows: list[dict[str, Any]] = []
    total: int | None = None
    for page in pages:
        body = json.loads(page.read_text(encoding="utf-8"))["body"]
        if total is not None and body["totalCount"] != total:
            raise ValueError(
                f"{page.name}: totalCount가 쪽마다 다르다 ({total} / {body['totalCount']})"
            )
        total = body["totalCount"]
        rows += body.get("items") or []
    if len(rows) != total:
        raise ValueError(f"{service_name}: totalCount {total}건인데 {len(rows)}건만 있다 (쪽 누락)")
    return rows


def _annex_rows(manifest: list[ManifestRow], snapshot: str) -> dict[int, ManifestRow]:
    found: dict[int, ManifestRow] = {}
    for row in manifest:
        match = re.match(rf"^regulation/{snapshot}/\[별표 ([12])\].*\.hwpx$", row.path)
        if match:
            found[int(match.group(1))] = row
    if set(found) != {1, 2}:
        raise FileNotFoundError(f"{snapshot}의 별표 1·2 HWPX가 매니페스트에 없다: {sorted(found)}")
    return found


def latest_snapshot(manifest: list[ManifestRow]) -> str:
    """DB 빌드 기준일: 성분 마스터 원본의 가장 늦은 날짜.

    회수 원본처럼 따로 갱신하는 원본의 날짜는 기준일이 아니다.
    """
    dates = {
        row.snapshot_date for row in manifest if row.snapshot_date and "/ingredients/" in row.path
    }
    if not dates:
        raise ValueError("매니페스트가 비어 있다")
    return max(dates)


def load_annex_tables(
    raw_dir: Path, manifest: list[ManifestRow], snapshot: str
) -> tuple[list[AnnexTable], AnnexSource]:
    """매니페스트에 기록된 별표 1·2 HWPX를 파싱한다. 출처(고시 번호·시행일)도 거기서 읽는다."""
    annex_rows = _annex_rows(manifest, snapshot)
    notice_numbers = {row.notice_no for row in annex_rows.values()}
    effective_dates = {row.effective_date for row in annex_rows.values()}
    if (
        len(notice_numbers) != 1
        or len(effective_dates) != 1
        or "" in notice_numbers | effective_dates
    ):
        raise ValueError("별표 1·2의 고시 번호·시행일이 비어 있거나 서로 다르다")
    source = AnnexSource(
        law_name=ANNEX_LAW_NAME,
        notice_no=notice_numbers.pop(),
        effective_date=date.fromisoformat(effective_dates.pop()),
    )
    tables: list[AnnexTable] = []
    for annex, row in sorted(annex_rows.items()):
        tables += parse_annex(raw_dir / row.path, annex, source)
    return tables, source


def build_all(raw_dir: Path, manifest_path: Path, db_path: Path, snapshot: str) -> BuildSummary:
    manifest = read_manifest(manifest_path)
    report = verify_manifest(raw_dir, manifest)
    if not report.ok:
        problems = [f"없음: {p}" for p in report.missing] + [
            f"해시 다름: {p}" for p in report.changed
        ]
        raise ManifestMismatchError("원본이 매니페스트와 다르다.\n" + "\n".join(problems))

    ingredients = build_ingredients(load_api_rows(raw_dir, snapshot, "ingredients"))
    regulation_entries = build_regulation_entries(load_api_rows(raw_dir, snapshot, "regulations"))

    tables, source = load_annex_tables(raw_dir, manifest, snapshot)

    rules = sum(len(t.entries) for t in tables)
    write_database(
        db_path,
        ingredients=ingredients,
        annex_tables=tables,
        regulation_entries=regulation_entries,
        source=source,
        meta={
            "snapshot": snapshot,
            "notice_no": source.notice_no,
            "effective_date": source.effective_date.isoformat(),
            "manifest_rows": str(len(manifest)),
            "ingredients": str(len(ingredients)),
            "regulation_rules": str(rules),
            "regulation_api_entries": str(len(regulation_entries)),
        },
    )
    return BuildSummary(
        snapshot=snapshot,
        ingredients=len(ingredients),
        regulation_rules=rules,
        regulation_api_entries=len(regulation_entries),
        notice_no=source.notice_no,
    )
