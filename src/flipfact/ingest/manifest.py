"""원본 파일의 sha256 목록(매니페스트)을 만들고 검증한다.

원본(`data/raw`)은 gitignore라서 저장소에는 "어떤 파일을 어디서 받았고 해시가 무엇인지"만
남긴다. 가공 파이프라인은 시작할 때 이 목록과 실제 파일을 비교하고, 다르면 멈춘다.
(원본이 바뀌었는데 모르고 넘어가는 일을 막는다.)
"""

import csv
import hashlib
import re
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field

HASH_CHUNK_BYTES = 1024 * 1024
TRACKED_DIRS = ("data_go_kr", "regulation")  # 매니페스트가 관리하는 `data/raw` 하위 폴더

# 별표 원문의 출처. 파일 안에는 고시 번호·시행일이 없어서 받을 때 적어 둔 값이다.
ANNEX_LAW_NAME = "화장품 안전기준 등에 관한 규정"
ANNEX_NOTICE_NO = "식품의약품안전처고시 제2026-19호"
ANNEX_EFFECTIVE_DATE = "2026-03-18"
ANNEX_SOURCE_URL = "https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000276068"
API_BASE = "https://apis.data.go.kr/1471000"
API_LICENSE = "이용허락범위 제한 없음 (포털 표기를 사용자가 확인해 전달, 2026-12-15)"
ANNEX_LICENSE = "재배포 가능 여부 미확인 (공개 배포 전 확인 필요)"

COLUMNS = (
    "path",
    "source",
    "snapshot_date",
    "sha256",
    "size_bytes",
    "retrieved_from",
    "notice_no",
    "effective_date",
    "license_checked",
)


class ManifestRow(BaseModel):
    path: str  # `data/raw` 기준 상대 경로 (/ 구분)
    source: str
    snapshot_date: str  # YYYYMMDD
    sha256: str
    size_bytes: int
    retrieved_from: str
    notice_no: str = ""
    effective_date: str = ""
    license_checked: str = ""


class VerifyReport(BaseModel):
    missing: list[str] = Field(default_factory=list)
    changed: list[str] = Field(default_factory=list)
    unlisted: list[str] = Field(default_factory=list)  # 경고만 하고 실패로 보지 않는다

    @property
    def ok(self) -> bool:
        return not self.missing and not self.changed


class _Meta(BaseModel):
    source: str
    retrieved_from: str
    notice_no: str = ""
    effective_date: str = ""
    license_checked: str = ""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _api_meta(source: str, service_path: str) -> Callable[[re.Match[str]], _Meta]:
    def build(_: re.Match[str]) -> _Meta:
        return _Meta(
            source=source,
            retrieved_from=f"{API_BASE}/{service_path} (scripts/fetch_data_go_kr.py)",
            license_checked=API_LICENSE,
        )

    return build


def _recall_meta(_: re.Match[str]) -> _Meta:
    return _Meta(
        source="공공데이터포털 15106958 회수·판매중지 정보",
        retrieved_from=f"{API_BASE}/CsmtcsRtrvlSleStpgeInfo/getCsmtcsRtrvlSleStpgeInfo "
        "(scripts/ingest_recalls.py)",
        license_checked="이용허락범위 제한 없음 (데이터셋 페이지·포털 약관 확인, 2026-12-29)",
    )


def _annex_meta(match: re.Match[str]) -> _Meta:
    kind = "HWPX(주 파서 입력)" if match["ext"] == "hwpx" else "PDF(사람 대조용)"
    return _Meta(
        source=f"{ANNEX_LAW_NAME} 별표 {match['no']} {kind}",
        retrieved_from=ANNEX_SOURCE_URL,
        notice_no=ANNEX_NOTICE_NO,
        effective_date=ANNEX_EFFECTIVE_DATE,
        license_checked=ANNEX_LICENSE,
    )


# 경로 규칙: 이 중 어느 것에도 맞지 않는 파일은 에러로 멈춘다 (분류되지 않은 원본을 숨기지 않는다).
_RULES: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], _Meta]], ...] = (
    (
        re.compile(r"^data_go_kr/\d{8}/ingredients/p\d{4}_n\d+\.json$"),
        _api_meta(
            "공공데이터포털 15111774 원료성분정보",
            "CsmtcsIngdCpntInfoService01/getCsmtcsIngdCpntInfoService01",
        ),
    ),
    (
        re.compile(r"^data_go_kr/\d{8}/regulations/p\d{4}_n\d+\.json$"),
        _api_meta(
            "공공데이터포털 15111773 규제정보",
            "CsmtcsReglMaterialInfoService/getCsmtcsReglMaterialInfoService",
        ),
    ),
    (re.compile(r"^data_go_kr/\d{8}/recalls/p\d{4}_n\d+\.json$"), _recall_meta),
    (
        re.compile(r"^regulation/\d{8}/\[별표 (?P<no>[12])\][^/]*\.(?P<ext>hwpx|pdf)$"),
        _annex_meta,
    ),
)


def _snapshot_date(relative: str) -> str:
    match = re.match(r"^[^/]+/(\d{8})/", relative)
    return match.group(1) if match else ""


def _describe(relative: str) -> _Meta:
    for pattern, build in _RULES:
        if match := pattern.match(relative):
            return build(match)
    raise ValueError(f"매니페스트 규칙에 맞지 않는 원본 파일이다: {relative}")


def _tracked_files(raw_dir: Path) -> list[Path]:
    files: list[Path] = []
    for name in TRACKED_DIRS:
        base = raw_dir / name
        if base.exists():
            files += [p for p in base.rglob("*") if p.is_file()]
    return sorted(files, key=lambda p: p.relative_to(raw_dir).as_posix())


def build_manifest(raw_dir: Path) -> list[ManifestRow]:
    """`data/raw`의 관리 대상 파일을 훑어 매니페스트 행을 만든다."""
    rows: list[ManifestRow] = []
    for path in _tracked_files(raw_dir):
        relative = path.relative_to(raw_dir).as_posix()
        meta = _describe(relative)
        rows.append(
            ManifestRow(
                path=relative,
                snapshot_date=_snapshot_date(relative),
                sha256=sha256_file(path),
                size_bytes=path.stat().st_size,
                **meta.model_dump(),
            )
        )
    return rows


def write_manifest(rows: list[ManifestRow], manifest_path: Path) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with manifest_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in sorted(rows, key=lambda r: r.path):
            writer.writerow(row.model_dump())


def read_manifest(manifest_path: Path) -> list[ManifestRow]:
    with manifest_path.open("r", encoding="utf-8", newline="") as handle:
        return [ManifestRow(**record) for record in csv.DictReader(handle)]  # type: ignore[arg-type]


def verify_manifest(raw_dir: Path, rows: list[ManifestRow]) -> VerifyReport:
    """매니페스트와 실제 파일을 비교한다. 없거나 해시가 다르면 실패, 목록에 없는 파일은 경고."""
    report = VerifyReport()
    listed = {row.path for row in rows}
    for row in rows:
        path = raw_dir / row.path
        if not path.is_file():
            report.missing.append(row.path)
        elif sha256_file(path) != row.sha256:
            report.changed.append(row.path)
    report.unlisted = [
        p.relative_to(raw_dir).as_posix()
        for p in _tracked_files(raw_dir)
        if p.relative_to(raw_dir).as_posix() not in listed
    ]
    return report
