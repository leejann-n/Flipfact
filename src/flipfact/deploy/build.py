"""배포 번들을 만든다 (ADR-035).

- 허용한 파일만 담는다: `flipfact.sqlite`, 마스터와 맞는 e5 행렬 1개, Chroma 폴더.
- sqlite에 허용 목록(`config.BUNDLE_ALLOWED_TABLES`) 밖의 테이블이 있으면 만들지 않는다.
- 같은 입력이면 같은 해시가 나오게 한다(파일 순서 정렬, 시각·소유자 고정, gzip 시각 0).
"""

from __future__ import annotations

import gzip
import hashlib
import io
import sqlite3
import tarfile
from pathlib import Path

from flipfact import config
from flipfact.deploy.manifest import (
    BundleData,
    BundleFile,
    BundleManifest,
    sha256_file,
)
from flipfact.normalize.embedding import cache_file_name
from flipfact.normalize.master import MasterTable

SQLITE_NAME = "flipfact.sqlite"
EMBEDDINGS_DIR = "embeddings"
CHROMA_DIR = "chroma"
_REQUIRED_META = ("snapshot", "effective_date", "notice_no")


class BundleBuildError(Exception):
    """번들을 만들 수 없다. 부분적으로 만들지 않는다."""


def build_bundle(
    source_dir: Path, out_dir: Path, *, model_name: str, commit: str, dirty: bool
) -> BundleManifest:
    """`source_dir`(= data/processed)에서 번들을 만들어 `out_dir`에 쓰고 매니페스트를 돌려준다."""
    db_path = source_dir / SQLITE_NAME
    if not db_path.is_file():
        raise BundleBuildError(f"{db_path}가 없다")
    _check_tables(db_path)
    data = _read_data_info(db_path)
    files = _collect(source_dir, db_path, model_name)

    out_dir.mkdir(parents=True, exist_ok=True)
    asset = f"flipfact-data-{data.snapshot}.tar.gz"
    archive = out_dir / asset
    entries = _write_archive(archive, source_dir, files)
    return BundleManifest(
        tag=f"data-{data.snapshot}",
        asset=asset,
        sha256=sha256_file(archive),
        size=archive.stat().st_size,
        data=data,
        embedding_model=model_name,
        built_from_commit=commit,
        built_from_dirty=dirty,
        files=entries,
    )


def _check_tables(db_path: Path) -> None:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        found = {
            row[0]
            for row in conn.execute(
                "select name from sqlite_master where type='table' and name not like 'sqlite_%'"
            )
        }
    finally:
        conn.close()
    extra = sorted(found - config.BUNDLE_ALLOWED_TABLES)
    if extra:
        raise BundleBuildError(f"허용 목록 밖의 테이블이 있어 번들을 만들지 않는다: {extra}")
    missing = sorted(config.BUNDLE_ALLOWED_TABLES - found)
    if missing:
        raise BundleBuildError(f"런타임에 필요한 테이블이 없다: {missing}")


def _read_data_info(db_path: Path) -> BundleData:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        meta = dict(conn.execute("select key, value from build_meta"))
    finally:
        conn.close()
    missing = [key for key in _REQUIRED_META if key not in meta]
    if missing:
        raise BundleBuildError(f"build_meta에 {missing}가 없다")
    return BundleData(
        snapshot=meta["snapshot"],
        effective_date=meta["effective_date"],
        notice_no=meta["notice_no"],
    )


def _collect(source_dir: Path, db_path: Path, model_name: str) -> list[str]:
    """번들에 넣을 상대 경로(정렬됨). 런타임이 실제로 읽는 이름만 고른다."""
    keys = list(MasterTable(db_path).by_key)
    matrix = f"{EMBEDDINGS_DIR}/{cache_file_name(model_name, keys)}"
    if not (source_dir / matrix).is_file():
        raise BundleBuildError(
            f"마스터와 맞는 임베딩 행렬({matrix})이 없다. "
            "없는 채로 배포하면 시작할 때 전체를 다시 임베딩한다(약 3분)."
        )
    chroma = source_dir / CHROMA_DIR
    if not chroma.is_dir():
        raise BundleBuildError(f"{chroma}가 없다")
    chroma_files = [p.relative_to(source_dir).as_posix() for p in chroma.rglob("*") if p.is_file()]
    if not chroma_files:
        raise BundleBuildError(f"{chroma}가 비어 있다")
    return sorted([SQLITE_NAME, matrix, *chroma_files])


def _write_archive(archive: Path, source_dir: Path, names: list[str]) -> list[BundleFile]:
    entries: list[BundleFile] = []
    with archive.open("wb") as raw:
        # filename=""·mtime=0: gzip 머리글에 이름과 시각이 들어가지 않게 한다
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
            with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
                for name in names:
                    data = (source_dir / name).read_bytes()
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    info.mtime = 0
                    info.mode = 0o644
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    tar.addfile(info, io.BytesIO(data))
                    entries.append(BundleFile(path=name, sha256=_sha256(data), size=len(data)))
    return entries


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
