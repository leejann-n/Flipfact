"""배포 번들 빌더 (ADR-035). 허용 목록 밖은 번들에 넣지 않고, 같은 입력은 같은 해시를 낸다."""

import hashlib
import os
import sqlite3
import tarfile
from pathlib import Path

import pytest

from deploy_fixtures import (
    MODEL,
    NOTICE_TEXT,
    RECALL_SNAPSHOT,
    SNAPSHOT,
    make_notice,
    make_source,
)
from flipfact import config
from flipfact.deploy.build import BundleBuildError, build_bundle
from flipfact.deploy.manifest import BundleManifest


def _build(source: Path, out: Path, *, notice: Path | None = None) -> BundleManifest:
    notice = notice or make_notice(out.parent / "notice")
    return build_bundle(source, out, model_name=MODEL, commit="abc1234", dirty=False, notice=notice)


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
    name = f"{SNAPSHOT}-recall-{RECALL_SNAPSHOT}"  # 성분 자료가 같아도 회수 자료가 다르면 새 태그
    assert manifest.tag == f"data-{name}" and manifest.asset == f"flipfact-data-{name}.tar.gz"
    assert manifest.data.recall_snapshot == RECALL_SNAPSHOT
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


def test_the_bundle_carries_the_attribution_file_unchanged(tmp_path: Path) -> None:
    """데이터는 MIT가 아니라 출처의 조건을 따른다. 번들만 받은 사람도 출처를 볼 수 있어야 한다."""
    manifest = _build(make_source(tmp_path / "src"), tmp_path / "out")
    archive = tmp_path / "out" / manifest.asset

    assert "ATTRIBUTION.md" in _members(archive)
    with tarfile.open(archive, "r:gz") as tar:
        assert tar.extractfile("ATTRIBUTION.md").read() == NOTICE_TEXT.encode("utf-8")  # type: ignore[union-attr]
    entry = next(f for f in manifest.files if f.path == "ATTRIBUTION.md")
    assert entry.sha256 == hashlib.sha256(NOTICE_TEXT.encode("utf-8")).hexdigest()


def test_line_endings_of_the_attribution_file_do_not_change_the_bundle_hash(tmp_path: Path) -> None:
    """Windows 작업 폴더는 CRLF일 수 있다. 어느 PC에서 만들어도 번들 해시가 같아야 한다."""
    source = make_source(tmp_path / "src")
    crlf = tmp_path / "crlf.md"
    crlf.write_bytes(NOTICE_TEXT.replace("\n", "\r\n").encode("utf-8"))

    lf_manifest = _build(source, tmp_path / "out1")
    crlf_manifest = _build(source, tmp_path / "out2", notice=crlf)

    assert lf_manifest.sha256 == crlf_manifest.sha256


def test_a_missing_attribution_file_stops_the_build(tmp_path: Path) -> None:
    source = make_source(tmp_path / "src")

    with pytest.raises(BundleBuildError, match="ATTRIBUTION"):
        _build(source, tmp_path / "out", notice=tmp_path / "nowhere" / "ATTRIBUTION.md")

    assert not (tmp_path / "out").exists() or not any((tmp_path / "out").iterdir())


def test_an_empty_attribution_file_stops_the_build(tmp_path: Path) -> None:
    empty = tmp_path / "empty.md"
    empty.write_text("  \n", encoding="utf-8")

    with pytest.raises(BundleBuildError, match="ATTRIBUTION"):
        _build(make_source(tmp_path / "src"), tmp_path / "out", notice=empty)


def test_changing_the_attribution_text_changes_the_bundle_hash(tmp_path: Path) -> None:
    source = make_source(tmp_path / "src")
    other = tmp_path / "other.md"
    other.write_text("# 다른 출처 문구\n", encoding="utf-8")

    first = _build(source, tmp_path / "out1")
    second = _build(source, tmp_path / "out2", notice=other)

    assert first.sha256 != second.sha256
    runtime = lambda m: [f for f in m.files if f.path != "ATTRIBUTION.md"]  # noqa: E731
    assert runtime(first) == runtime(second)  # 런타임 데이터 파일은 그대로다


def test_the_committed_attribution_names_every_source_in_the_bundle() -> None:
    """번들에 들어가는 데이터의 출처가 빠지면 안 된다. 데이터는 MIT가 아니다."""
    root = Path(__file__).resolve().parents[1]
    text = (root / config.DEPLOY_BUNDLE_NOTICE_SOURCE).read_text(encoding="utf-8")

    for required in (
        "MIT가 아닙니다",  # 코드와 데이터의 라이선스가 다르다는 말
        "원료성분정보",
        "15111774",
        "규제정보",
        "15111773",
        "제2026-19호",
        "2026-03-18",
        "law.go.kr",
        "저작권법 제7조",
        "법률 자문이 아닙니다",
        "multilingual-e5-small",
        "arXiv:2402.05672",
        "20261215",
        "15106958",
        "recalls.sqlite",
    ):
        assert required in text, required
    assert "Open Beauty Facts" in text.split("들어 있지 않은 것")[1]  # OBF는 번들 밖이다


def test_the_attribution_data_date_matches_the_bundle_manifest() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / config.DEPLOY_BUNDLE_NOTICE_SOURCE).read_text(encoding="utf-8")
    manifest = BundleManifest.load(root / config.DEPLOY_BUNDLE_MANIFEST)

    assert f"데이터 기준일: {manifest.data.snapshot}" in text
    assert manifest.data.notice_no.replace("식품의약품안전처고시 ", "") in text
    assert manifest.data.effective_date in text
    assert f"회수·판매중지 수집일: {manifest.data.recall_snapshot}" in text


def test_archive_and_manifest_list_files_in_sorted_order(tmp_path: Path) -> None:
    """파일 순서가 정해져 있어야 같은 입력이 같은 해시를 낸다."""
    manifest = _build(make_source(tmp_path / "src"), tmp_path / "out")
    with tarfile.open(tmp_path / "out" / manifest.asset, "r:gz") as tar:
        in_archive = [m.name for m in tar.getmembers()]

    assert in_archive == sorted(in_archive)
    assert [f.path for f in manifest.files] == in_archive


def test_the_bundle_carries_the_recall_data(tmp_path: Path) -> None:
    manifest = _build(make_source(tmp_path / "src"), tmp_path / "out")

    assert "recalls.sqlite" in _members(tmp_path / "out" / manifest.asset)


def test_missing_recall_data_stops_the_build(tmp_path: Path) -> None:
    source = make_source(tmp_path / "src")
    (source / "recalls.sqlite").unlink()

    with pytest.raises(BundleBuildError, match="recalls.sqlite"):
        _build(source, tmp_path / "out")


@pytest.mark.parametrize(
    "statement",
    ["create table extra (x)", "alter table recalls add column address text"],
)
def test_an_unexpected_table_or_column_in_recall_data_stops_the_build(
    tmp_path: Path, statement: str
) -> None:
    """원본에는 업체 주소와 사업자번호가 있다. 가공 결과에 섞이면 배포하지 않는다."""
    source = make_source(tmp_path / "src")
    with sqlite3.connect(source / "recalls.sqlite") as conn:
        conn.execute(statement)
    conn.close()

    with pytest.raises(BundleBuildError, match="recalls"):
        _build(source, tmp_path / "out")
