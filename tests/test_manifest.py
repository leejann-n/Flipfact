"""원본 매니페스트 테스트."""

from pathlib import Path

import pytest

from flipfact.ingest.manifest import (
    ANNEX_EFFECTIVE_DATE,
    ANNEX_NOTICE_NO,
    build_manifest,
    read_manifest,
    sha256_file,
    verify_manifest,
    write_manifest,
)

ANNEX1 = "regulation/20261215/[별표 1] 사용할 수 없는 원료(화장품 안전기준 등에 관한 규정).hwpx"


def make_raw(tmp_path: Path) -> Path:
    raw = tmp_path / "raw"
    files = {
        "data_go_kr/20261215/ingredients/p0001_n500.json": '{"a": 1}',
        "data_go_kr/20261215/regulations/p0001_n500.json": '{"b": 2}',
        ANNEX1: "hwpx-bytes",
        "regulation/20261215/[별표 2] 사용상의 제한이 필요한 원료(x).pdf": "pdf-bytes",
        "knowledge/ignored.md": "관리 대상이 아니다",
    }
    for rel, content in files.items():
        path = raw / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return raw


def test_sha256_matches_known_value(tmp_path: Path) -> None:
    path = tmp_path / "f.txt"
    path.write_bytes(b"abc")

    assert sha256_file(path) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_build_manifest_covers_only_tracked_dirs_with_metadata(tmp_path: Path) -> None:
    rows = {r.path: r for r in build_manifest(make_raw(tmp_path))}

    assert len(rows) == 4  # knowledge/는 관리 대상이 아니다
    api = rows["data_go_kr/20261215/ingredients/p0001_n500.json"]
    assert api.snapshot_date == "20261215"
    assert "15111774" in api.source
    assert "serviceKey" not in api.retrieved_from  # 인증키는 매니페스트에 없다
    assert api.notice_no == ""
    annex = rows[ANNEX1]
    assert annex.notice_no == ANNEX_NOTICE_NO
    assert annex.effective_date == ANNEX_EFFECTIVE_DATE
    assert "HWPX" in annex.source
    assert annex.license_checked.startswith("재배포 가능 여부 미확인")


def test_csv_roundtrip_preserves_rows_and_is_deterministic(tmp_path: Path) -> None:
    rows = build_manifest(make_raw(tmp_path))
    first, second = tmp_path / "a.csv", tmp_path / "b.csv"

    write_manifest(rows, first)
    write_manifest(list(reversed(rows)), second)  # 입력 순서가 달라도 같은 파일

    assert first.read_bytes() == second.read_bytes()
    assert read_manifest(first) == sorted(rows, key=lambda r: r.path)
    assert b"\r\n" not in first.read_bytes()


def test_verify_passes_when_nothing_changed(tmp_path: Path) -> None:
    raw = make_raw(tmp_path)

    report = verify_manifest(raw, build_manifest(raw))

    assert report.ok
    assert report.unlisted == []


def test_verify_detects_changed_and_missing_files(tmp_path: Path) -> None:
    raw = make_raw(tmp_path)
    rows = build_manifest(raw)
    (raw / ANNEX1).write_text("조용히 바뀐 내용", encoding="utf-8")
    (raw / "data_go_kr/20261215/regulations/p0001_n500.json").unlink()

    report = verify_manifest(raw, rows)

    assert not report.ok
    assert report.changed == [ANNEX1]
    assert report.missing == ["data_go_kr/20261215/regulations/p0001_n500.json"]


def test_verify_reports_unlisted_files_as_warning_only(tmp_path: Path) -> None:
    raw = make_raw(tmp_path)
    rows = build_manifest(raw)
    extra = raw / "data_go_kr/20270101/ingredients/p0001_n500.json"
    extra.parent.mkdir(parents=True)
    extra.write_text("{}", encoding="utf-8")

    report = verify_manifest(raw, rows)

    assert report.ok
    assert report.unlisted == ["data_go_kr/20270101/ingredients/p0001_n500.json"]


def test_unclassified_file_stops_manifest_build(tmp_path: Path) -> None:
    raw = make_raw(tmp_path)
    (raw / "regulation/20261215/모르는파일.txt").write_text("?", encoding="utf-8")

    with pytest.raises(ValueError, match="모르는파일"):
        build_manifest(raw)
