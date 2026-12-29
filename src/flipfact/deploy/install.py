"""번들을 검증하고 설치한다 (ADR-035).

원칙: **검증이 모두 끝나기 전에는 대상 폴더를 바꾸지 않는다.** 하나라도 어긋나면 예외를 내고
앱은 시작하지 않는다(부분 실행 금지, 절대 원칙 5).

순서: 압축 파일의 크기·sha256 → 멤버 경로 검사 → 임시 폴더에 풀며 파일별 해시 검사 → 자리 바꾸기
→ 설치 표시(스탬프) 기록. 스탬프는 맨 마지막에 `complete: true`로 확정한다.
자리 바꾸기 도중 중단돼도 스탬프가 `complete: false`로 남아 다음 시작에서 다시 설치한다.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from typing import Protocol

from flipfact import config
from flipfact.deploy.manifest import BundleFile, BundleManifest, sha256_file

_CHUNK = 1024 * 1024
_STAGING = ".bundle_staging"


class BundleError(Exception):
    """번들을 설치할 수 없다."""


class BundleVerificationError(BundleError):
    """내려받은 번들이 매니페스트와 다르다 (해시·크기)."""


class BundleDownloader(Protocol):
    def download(self, manifest: BundleManifest, dest: Path) -> None: ...


def ensure_bundle(
    manifest: BundleManifest,
    target: Path,
    downloader: BundleDownloader | None,
    *,
    overwrite_unmarked: bool = False,
) -> str:
    """시작할 때 부른다. `already`·`local`·`installed` 중 하나를 돌려주거나 예외를 낸다."""
    if is_installed(manifest, target):
        return "already"
    if downloader is None:
        # 회수 조회는 선택 기능이다. 로컬에 없으면 화면이 "데이터 없음"이라고 말한다
        optional = config.RECALL_DB_PATH.name
        missing = [p for p in _missing_files(manifest, target) if p != optional]
        if missing:
            raise BundleError(
                f"데이터 파일이 없다: {missing[:3]}{' …' if len(missing) > 3 else ''}. "
                "번들 저장소(FLIPFACT_BUNDLE_REPO)를 지정하거나 로컬 데이터를 만든다."
            )
        return "local"  # 로컬 개발: 번들 검증 없이 가진 데이터를 쓴다
    with tempfile.TemporaryDirectory(prefix="flipfact_bundle_") as tmp:
        archive = Path(tmp) / manifest.asset
        downloader.download(manifest, archive)
        install_bundle(archive, manifest, target, overwrite_unmarked=overwrite_unmarked)
    return "installed"


def is_installed(manifest: BundleManifest, target: Path) -> bool:
    stamp = _read_stamp(target)
    if not stamp or stamp.get("sha256") != manifest.sha256 or stamp.get("complete") is not True:
        return False
    return not _missing_files(manifest, target)


def install_bundle(
    archive: Path, manifest: BundleManifest, target: Path, *, overwrite_unmarked: bool = False
) -> None:
    _verify_archive(archive, manifest)
    wanted = {entry.path: entry for entry in manifest.files}
    for path in wanted:
        _check_path(path)
    if sum(entry.size for entry in manifest.files) > config.DEPLOY_BUNDLE_MAX_UNPACKED_BYTES:
        raise BundleVerificationError("매니페스트의 파일 크기 합이 상한을 넘는다")
    if _read_stamp(target) is None and not overwrite_unmarked and _has_runtime_files(target):
        raise BundleError(
            f"{target}에 번들이 아닌 데이터가 있어 덮어쓰지 않는다. "
            "덮어써도 되면 overwrite_unmarked를 켠다."
        )

    target.mkdir(parents=True, exist_ok=True)
    staging = target / _STAGING
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    try:
        _extract_verified(archive, wanted, staging)
        _write_stamp(target, manifest, complete=False)
        _swap_in(staging, target, list(wanted))
        _write_stamp(target, manifest, complete=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _verify_archive(archive: Path, manifest: BundleManifest) -> None:
    if manifest.size > config.DEPLOY_BUNDLE_MAX_BYTES:
        raise BundleVerificationError(
            f"매니페스트의 번들 크기({manifest.size:,}B)가 "
            f"상한({config.DEPLOY_BUNDLE_MAX_BYTES:,}B)을 넘는다"
        )
    actual = archive.stat().st_size
    if actual != manifest.size:
        raise BundleVerificationError(
            f"번들 크기가 다르다: {actual:,}B (매니페스트 {manifest.size:,}B)"
        )
    if sha256_file(archive) != manifest.sha256:
        raise BundleVerificationError("번들 sha256이 매니페스트와 다르다")


def _check_path(name: str) -> None:
    """상대 경로이고 `..`·역슬래시·절대 경로가 없으며, 런타임이 읽는 위치 안에 있어야 한다."""
    parts = PurePosixPath(name).parts
    bad = (
        not name
        or "\\" in name
        or "\x00" in name
        or name.startswith("/")
        or ":" in parts[0]
        or any(p in ("", ".", "..") for p in parts)
    )
    allowed = (
        name == "flipfact.sqlite"
        or name == config.RECALL_DB_PATH.name
        or name == config.DEPLOY_BUNDLE_NOTICE_NAME
        or (len(parts) == 2 and parts[0] == "embeddings" and name.endswith(".npy"))
        or (len(parts) >= 2 and parts[0] == "chroma")
    )
    if bad or not allowed:
        raise BundleError(f"허용하지 않는 경로: {name!r}")


def _extract_verified(archive: Path, wanted: dict[str, BundleFile], staging: Path) -> None:
    seen: set[str] = set()
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            _check_path(member.name)
            if not member.isreg():
                raise BundleError(f"일반 파일이 아닌 항목: {member.name!r}")
            entry = wanted.get(member.name)
            if entry is None:
                raise BundleError(f"매니페스트에 없는 파일: {member.name!r}")
            if member.name in seen:
                raise BundleError(f"같은 파일이 두 번 들어 있다: {member.name!r}")
            seen.add(member.name)
            _write_member(tar, member, entry, staging)
    missing = sorted(set(wanted) - seen)
    if missing:
        raise BundleVerificationError(f"매니페스트에 있는 파일이 번들에 없다: {missing[:3]}")


def _write_member(
    tar: tarfile.TarFile, member: tarfile.TarInfo, entry: BundleFile, staging: Path
) -> None:
    if member.size != entry.size:
        raise BundleVerificationError(f"{member.name}: 크기가 매니페스트와 다르다")
    dest = staging / member.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    source = tar.extractfile(member)
    assert source is not None
    with dest.open("wb") as out:
        remaining = member.size
        while remaining > 0:
            chunk = source.read(min(_CHUNK, remaining))
            if not chunk:
                raise BundleVerificationError(f"{member.name}: 내용이 모자란다")
            digest.update(chunk)
            out.write(chunk)
            remaining -= len(chunk)
    if digest.hexdigest() != entry.sha256:
        raise BundleVerificationError(f"{member.name}: sha256이 매니페스트와 다르다")


def _swap_in(staging: Path, target: Path, names: list[str]) -> None:
    """최상위 단위(sqlite 파일, 행렬 파일, chroma 폴더 통째)로 자리를 바꾼다."""
    units = sorted({n.split("/")[0] if n.startswith("chroma/") else n for n in names})
    for unit in units:
        source, dest = staging / unit, target / unit
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_dir():
            shutil.rmtree(dest)  # 옛 Chroma 조각이 남지 않게 폴더를 통째로 바꾼다
        source.replace(dest)


def _missing_files(manifest: BundleManifest, target: Path) -> list[str]:
    """런타임이 읽는 파일 중 없는 것. 출처 파일은 문서라 로컬 개발 폴더에 없어도 막지 않는다."""
    return [
        e.path
        for e in manifest.files
        if e.path != config.DEPLOY_BUNDLE_NOTICE_NAME and not (target / e.path).is_file()
    ]


def _has_runtime_files(target: Path) -> bool:
    return (target / "flipfact.sqlite").exists() or (target / "chroma").exists()


def _stamp_path(target: Path) -> Path:
    return target / config.DEPLOY_BUNDLE_STAMP


def _read_stamp(target: Path) -> dict[str, object] | None:
    try:
        return json.loads(_stamp_path(target).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_stamp(target: Path, manifest: BundleManifest, *, complete: bool) -> None:
    body = {"sha256": manifest.sha256, "tag": manifest.tag, "complete": complete}
    _stamp_path(target).write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
