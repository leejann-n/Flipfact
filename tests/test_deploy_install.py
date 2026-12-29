"""번들 설치 (ADR-035). 검증 전에는 대상 폴더를 건드리지 않고, 실패하면 시작을 거부한다."""

import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from deploy_fixtures import MODEL, NOTICE_TEXT, make_notice, make_source
from flipfact import config
from flipfact.deploy.build import build_bundle
from flipfact.deploy.install import (
    BundleError,
    BundleVerificationError,
    ensure_bundle,
    install_bundle,
    is_installed,
)
from flipfact.deploy.manifest import BundleFile, BundleManifest


def _built(tmp_path: Path) -> tuple[Path, BundleManifest, Path]:
    source = make_source(tmp_path / "src")
    manifest = build_bundle(
        source,
        tmp_path / "out",
        model_name=MODEL,
        commit="c0ffee",
        dirty=False,
        notice=make_notice(tmp_path / "notice"),
    )
    return tmp_path / "out" / manifest.asset, manifest, source


def _tar_gz(members: list[tuple[str, bytes]]) -> bytes:
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tar:
            for name, data in members:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return raw.getvalue()


def _manifest_for(
    members: list[tuple[str, bytes]], archive: bytes, base: BundleManifest
) -> BundleManifest:
    """직접 만든 압축 파일에 맞는 매니페스트 (둘이 서로 맞아도 막아야 하는 경우용)."""
    files = [
        BundleFile(path=n, sha256=hashlib.sha256(d).hexdigest(), size=len(d)) for n, d in members
    ]
    return base.model_copy(
        update={"sha256": hashlib.sha256(archive).hexdigest(), "size": len(archive), "files": files}
    )


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_install_puts_verified_files_in_place_and_marks_the_bundle(tmp_path: Path) -> None:
    archive, manifest, source = _built(tmp_path)
    target = tmp_path / "target"

    install_bundle(archive, manifest, target)

    for entry in manifest.files:
        if entry.path == "ATTRIBUTION.md":
            assert (target / entry.path).read_text(encoding="utf-8") == NOTICE_TEXT
        else:
            assert (target / entry.path).read_bytes() == (source / entry.path).read_bytes()
    assert is_installed(manifest, target)
    assert not [p for p in target.iterdir() if p.name.startswith(".bundle_staging")]


def test_a_changed_byte_in_the_archive_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    data = bytearray(archive.read_bytes())
    data[len(data) // 2] ^= 0xFF
    archive.write_bytes(bytes(data))
    target = tmp_path / "target"

    with pytest.raises(BundleVerificationError, match="sha256"):
        install_bundle(archive, manifest, target)

    assert not target.exists() or not any(target.iterdir())


def test_a_truncated_archive_is_refused(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    archive.write_bytes(archive.read_bytes()[: manifest.size // 2])

    with pytest.raises(BundleVerificationError, match="크기"):
        install_bundle(archive, manifest, tmp_path / "target")


@pytest.mark.parametrize(
    "name", ["../evil.txt", "/abs/evil.txt", "chroma/../../evil.txt", "chroma\\x"]
)
def test_unsafe_member_paths_are_refused_even_if_the_manifest_lists_them(
    tmp_path: Path, name: str
) -> None:
    _, base, _ = _built(tmp_path)
    members = [("flipfact.sqlite", b"db"), (name, b"evil")]
    archive_bytes = _tar_gz(members)
    archive = tmp_path / "evil.tar.gz"
    archive.write_bytes(archive_bytes)
    target = tmp_path / "target"

    with pytest.raises(BundleError, match="경로"):
        install_bundle(archive, _manifest_for(members, archive_bytes, base), target)

    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "abs").exists()
    assert not target.exists() or not any(target.iterdir())


def test_a_file_outside_the_runtime_layout_is_refused(tmp_path: Path) -> None:
    """매니페스트가 맞아도 `.flipfact_bundle.json`(설치 표시)이나 임의 이름은 쓰지 못한다."""
    _, base, _ = _built(tmp_path)
    members = [("flipfact.sqlite", b"db"), (config.DEPLOY_BUNDLE_STAMP, b"{}")]
    archive_bytes = _tar_gz(members)
    archive = tmp_path / "x.tar.gz"
    archive.write_bytes(archive_bytes)

    with pytest.raises(BundleError, match="경로"):
        install_bundle(archive, _manifest_for(members, archive_bytes, base), tmp_path / "target")


def test_a_member_missing_from_the_manifest_is_refused(tmp_path: Path) -> None:
    _, base, _ = _built(tmp_path)
    members = [("flipfact.sqlite", b"db"), ("chroma/extra.bin", b"x")]
    archive_bytes = _tar_gz(members)
    archive = tmp_path / "x.tar.gz"
    archive.write_bytes(archive_bytes)
    manifest = _manifest_for(members[:1], archive_bytes, base)

    with pytest.raises(BundleError, match="매니페스트"):
        install_bundle(archive, manifest, tmp_path / "target")


def test_a_member_whose_hash_differs_from_the_manifest_is_refused(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    bad = [
        f.model_copy(update={"sha256": "0" * 64}) if f.path == "flipfact.sqlite" else f
        for f in manifest.files
    ]
    target = tmp_path / "target"

    with pytest.raises(BundleVerificationError, match="flipfact.sqlite"):
        install_bundle(archive, manifest.model_copy(update={"files": bad}), target)

    assert not target.exists() or not any(target.iterdir())


def test_an_unmarked_local_file_is_not_overwritten_by_default(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    (target / "flipfact.sqlite").write_bytes(b"my local data")

    with pytest.raises(BundleError, match="덮어"):
        install_bundle(archive, manifest, target)

    assert (target / "flipfact.sqlite").read_bytes() == b"my local data"
    install_bundle(archive, manifest, target, overwrite_unmarked=True)
    assert is_installed(manifest, target)


def test_an_installed_bundle_can_be_replaced_by_a_newer_one(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    target = tmp_path / "target"
    install_bundle(archive, manifest, target)
    (target / "chroma" / "stale.bin").write_bytes(b"old segment")

    install_bundle(archive, manifest, target)

    assert not (target / "chroma" / "stale.bin").exists()  # 옛 Chroma 조각이 남지 않는다


def test_is_installed_needs_the_same_bundle_and_all_files(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    target = tmp_path / "target"
    install_bundle(archive, manifest, target)
    assert is_installed(manifest, target)

    assert not is_installed(manifest.model_copy(update={"sha256": "1" * 64}), target)
    (target / "flipfact.sqlite").unlink()
    assert not is_installed(manifest, target)


class _FakeDownloader:
    def __init__(self, archive: Path | None) -> None:
        self.archive = archive
        self.calls = 0

    def download(self, manifest: BundleManifest, dest: Path) -> None:
        self.calls += 1
        assert self.archive is not None
        dest.write_bytes(self.archive.read_bytes())


def test_ensure_does_not_download_when_the_bundle_is_already_installed(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    target = tmp_path / "target"
    install_bundle(archive, manifest, target)
    downloader = _FakeDownloader(archive)

    assert ensure_bundle(manifest, target, downloader) == "already"
    assert downloader.calls == 0


def test_ensure_downloads_verifies_and_installs(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    target = tmp_path / "target"
    downloader = _FakeDownloader(archive)

    assert ensure_bundle(manifest, target, downloader) == "installed"
    assert downloader.calls == 1 and is_installed(manifest, target)


def test_ensure_refuses_a_download_that_does_not_match_the_manifest(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    tampered = tmp_path / "tampered.tar.gz"
    tampered.write_bytes(archive.read_bytes()[:-10] + b"0123456789")
    target = tmp_path / "target"

    with pytest.raises(BundleVerificationError):
        ensure_bundle(manifest, target, _FakeDownloader(tampered))

    assert not target.exists() or not any(target.iterdir())


def test_without_a_downloader_local_files_are_used_if_complete(tmp_path: Path) -> None:
    _, manifest, source = _built(tmp_path)

    assert ensure_bundle(manifest, source, None) == "local"


def test_without_a_downloader_missing_files_stop_the_start(tmp_path: Path) -> None:
    _, manifest, source = _built(tmp_path)
    (source / "flipfact.sqlite").unlink()

    with pytest.raises(BundleError, match="flipfact.sqlite"):
        ensure_bundle(manifest, source, None)


def test_a_manifest_that_claims_an_oversized_bundle_is_refused(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    huge = manifest.model_copy(update={"size": config.DEPLOY_BUNDLE_MAX_BYTES + 1})

    with pytest.raises(BundleVerificationError, match="상한"):
        install_bundle(archive, huge, tmp_path / "target")


def test_the_stamp_is_valid_json_with_the_bundle_hash(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    target = tmp_path / "target"

    install_bundle(archive, manifest, target)

    stamp = json.loads((target / config.DEPLOY_BUNDLE_STAMP).read_text(encoding="utf-8"))
    assert stamp["sha256"] == manifest.sha256 and stamp["complete"] is True


def test_the_attribution_file_is_installed_next_to_the_data(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    target = tmp_path / "target"

    install_bundle(archive, manifest, target)

    assert (target / "ATTRIBUTION.md").read_text(encoding="utf-8") == NOTICE_TEXT
    assert is_installed(manifest, target)


def test_local_data_without_the_attribution_file_still_starts(tmp_path: Path) -> None:
    """로컬 개발 폴더(data/processed)에는 출처 파일이 없다. 문서라서 시작을 막지 않는다."""
    _, manifest, source = _built(tmp_path)

    assert not (source / "ATTRIBUTION.md").exists()
    assert ensure_bundle(manifest, source, None) == "local"


@pytest.mark.parametrize("name", ["NOTICE.txt", "NOTICE.md", "attribution.md", "x/ATTRIBUTION.md"])
def test_only_the_exact_attribution_name_is_allowed_at_the_root(tmp_path: Path, name: str) -> None:
    archive, manifest, _ = _built(tmp_path)
    entry = next(f for f in manifest.files if f.path == "ATTRIBUTION.md")
    renamed = manifest.model_copy(
        update={
            "files": [f for f in manifest.files if f is not entry]
            + [BundleFile(path=name, sha256=entry.sha256, size=entry.size)]
        }
    )

    with pytest.raises(BundleError, match="허용하지 않는 경로"):
        install_bundle(archive, renamed, tmp_path / "target")


def test_a_tampered_attribution_file_is_refused(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    target = tmp_path / "target"
    tampered = _tar_gz(
        [("ATTRIBUTION.md", b"# no license here\n")]
        + [
            (f.path, (_source_bytes(tmp_path, f.path)))
            for f in manifest.files
            if f.path != "ATTRIBUTION.md"
        ]
    )
    bad = tmp_path / "bad.tar.gz"
    bad.write_bytes(tampered)
    fixed = manifest.model_copy(
        update={"sha256": hashlib.sha256(tampered).hexdigest(), "size": len(tampered)}
    )

    with pytest.raises(BundleVerificationError, match="ATTRIBUTION.md"):
        install_bundle(bad, fixed, target)

    assert not target.exists() or not any(target.iterdir())


def _source_bytes(tmp_path: Path, name: str) -> bytes:
    return (tmp_path / "src" / name).read_bytes()


def test_local_data_without_recalls_still_starts(tmp_path: Path) -> None:
    """회수 데이터는 API 키가 있어야 만든다. 로컬 개발은 없어도 시작하고 화면이 "없음"을 말한다."""
    _, manifest, source = _built(tmp_path)
    (source / "recalls.sqlite").unlink()

    assert ensure_bundle(manifest, source, None) == "local"


def test_an_installed_bundle_missing_recalls_is_not_complete(tmp_path: Path) -> None:
    archive, manifest, _ = _built(tmp_path)
    target = tmp_path / "target"
    install_bundle(archive, manifest, target)
    (target / "recalls.sqlite").unlink()

    assert not is_installed(manifest, target)
