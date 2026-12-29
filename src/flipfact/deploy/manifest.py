"""번들 매니페스트(`data/manifests/deploy_bundle.json`). 번들의 해시와 데이터 기준일을 고정한다."""

from __future__ import annotations

import hashlib
from pathlib import Path

from pydantic import BaseModel, ConfigDict

MANIFEST_SCHEMA_VERSION = 1
_CHUNK = 1024 * 1024


class BundleFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str  # 번들 안 경로 (설치 폴더 기준, `/` 구분)
    sha256: str
    size: int


class BundleData(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot: str  # 원료성분정보·규제정보 API 수집일 (YYYYMMDD)
    effective_date: str  # 고시 시행일
    notice_no: str
    recall_snapshot: str | None = None  # 회수·판매중지 수집일. Phase 09 전 번들에는 없다


class BundleManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int = MANIFEST_SCHEMA_VERSION
    tag: str  # Release 태그
    asset: str  # Release 파일 이름
    sha256: str  # 번들(tar.gz) 전체의 해시
    size: int
    data: BundleData
    embedding_model: str
    built_from_commit: str  # 번들을 만들 때의 커밋 (이 매니페스트를 담은 커밋보다 앞선다)
    built_from_dirty: bool  # 만들 때 추적 파일에 커밋 안 된 변경이 있었는지
    files: list[BundleFile]

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")

    @classmethod
    def load(cls, path: Path) -> BundleManifest:
        return cls.model_validate_json(path.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
