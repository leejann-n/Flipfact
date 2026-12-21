"""배포 번들 빌더 (ADR-035). 허용 목록 밖은 번들에 넣지 않고, 같은 입력은 같은 해시를 낸다."""

import hashlib
import os
import tarfile
from pathlib import Path

import pytest

from deploy_fixtures import MODEL, SNAPSHOT, make_source
from flipfact.deploy.build import BundleBuildError, build_bundle
from flipfact.deploy.manifest import BundleManifest


def _build(source: Path, out: Path) -> BundleManifest:
    return build_bundle(source, out, model_name=MODEL, commit="abc1234", dirty=False)


def _members(archive: Path) -> list[str]:
    with tarfile.open(archive, "r:gz") as tar:
        return sorted(m.name for m in tar.getmembers())


def test_bundle_has_only_the_runtime_files(tmp_path: Path) -> None:
    manifest = _build(make_source(tmp_path / "src"), tmp_path / "out")

    names = _members(tmp_path / "out" / manifest.asset)

    assert "flipfact.sqlite" in names
    assert "chroma/chroma.sqlite3" in names and "chroma/seg-1/data_level0.bin" in names
    assert [n for n in names if n.startswith("embeddings/")] == [
        n for n in names if n.startswith(f"embeddings/{MODEL}_")
    ]
    assert len([n for n in names if n.startswith("embeddings/")]) == 1
    forbidden = ("bge-m3", "llm_calls", "ocr_candidates", "guard_log", "verify_log")
    assert not [n for n in names if any(word in n for word in forbidden)]


def test_manifest_matches_the_real_files(tmp_path: Path) -> None:
    manifest = _build(make_source(tmp_path / "src"), tmp_path / "out")
    archive = tmp_path / "out" / manifest.asset

    assert manifest.sha256 == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert manifest.size == archive.stat().st_size
    assert (
        manifest.tag == f"data-{SNAPSHOT}" and manifest.asset == f"flipfact-data-{SNAPSHOT}.tar.gz"
    )
    assert manifest.data.snapshot == SNAPSHOT and manifest.data.effective_date == "2026-03-18"
    assert manifest.built_from_commit == "abc1234" and manifest.embedding_model == MODEL
    with tarfile.open(archive, "r:gz") as tar:
        for entry in manifest.files:
            data = tar.extractfile(entry.path).read()  # type: ignore[union-attr]
            assert hashlib.sha256(data).hexdigest() == entry.sha256 and len(data) == entry.size
    assert sorted(f.path for f in manifest.files) == _members(archive)


def test_a_table_outside_the_allow_list_stops_the_build(tmp_path: Path) -> None:
    source = make_source(tmp_path / "src", extra_table="products_raw")

    with pytest.raises(BundleBuildError, match="products_raw"):
        _build(source, tmp_path / "out")

    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").iterdir())


def test_a_missing_runtime_table_stops_the_build(tmp_path: Path) -> None:
    source = make_source(tmp_path / "src", drop_table="regulation_rules")

    with pytest.raises(BundleBuildError, match="regulation_rules"):
        _build(source, tmp_path / "out")


def test_a_matrix_that_does_not_match_the_master_stops_the_build(tmp_path: Path) -> None:
    """마스터가 바뀌었는데 옛 행렬이 남아 있으면, 런타임이 조용히 다시 임베딩하게 된다."""
    source = make_source(tmp_path / "src", stale_matrix=True)

    with pytest.raises(BundleBuildError, match="행렬"):
        _build(source, tmp_path / "out")


def test_same_input_gives_the_same_hash_even_if_file_times_change(tmp_path: Path) -> None:
    source = make_source(tmp_path / "src")
    first = _build(source, tmp_path / "out1")
    for path in source.rglob("*"):
        os.utime(path, (1_900_000_000, 1_900_000_000))
    second = _build(source, tmp_path / "out2")

    assert first.sha256 == second.sha256


def test_manifest_round_trips_and_rejects_unknown_fields(tmp_path: Path) -> None:
    manifest = _build(make_source(tmp_path / "src"), tmp_path / "out")
    path = tmp_path / "deploy_bundle.json"

    manifest.save(path)

    assert BundleManifest.load(path) == manifest
    path.write_text(
        path.read_text(encoding="utf-8").replace("{", '{"surprise": 1,', 1), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        BundleManifest.load(path)
