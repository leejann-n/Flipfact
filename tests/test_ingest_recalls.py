"""회수·판매중지 원본을 정제해 SQLite에 담는 코드의 테스트. 업체·제품 이름은 가상이다."""

import json
from pathlib import Path

from flipfact.clients.data_go_kr import RECALLS
from flipfact.ingest.manifest import build_manifest
from flipfact.ingest.pipeline import latest_snapshot
from flipfact.ingest.recalls import build_recalls, read_recalls, write_recalls

ROW = {
    "ENTP_NAME": "가상화장품",
    "ITEM_NAME": " 가상 수분 크림 ",
    "DISPS_CONT": "품질부적합",
    "RECALL_COMMAND_DATE": "20261120",
    "OPEN_END_DATE": "20291119",
    "MAKE_NO": "A001",
    "ETC": None,
    "MAKE_DATE": None,
    "VALID_DATE": None,
    "TARGET_PACK_UNIT": None,
    "ADDR": "가상시 가상로 1",
    "BIZRNO": "0000000000",
}


def test_recall_service_points_at_the_recall_api() -> None:
    assert RECALLS.url.endswith("/CsmtcsRtrvlSleStpgeInfo/getCsmtcsRtrvlSleStpgeInfo")


def test_address_and_business_number_are_not_kept() -> None:
    dumped = build_recalls([ROW])[0].model_dump_json()
    assert "가상로" not in dumped
    assert "0000000000" not in dumped


def test_names_are_trimmed_and_empty_fields_become_empty_strings() -> None:
    record = build_recalls([ROW])[0]
    assert (record.item_name, record.note) == ("가상 수분 크림", "")


def test_ids_are_stable_and_duplicates_are_dropped() -> None:
    other = {**ROW, "MAKE_NO": "A002"}
    first = build_recalls([ROW, other, dict(ROW)])
    again = build_recalls([other, ROW])
    assert len(first) == 2
    assert [r.source_id for r in first] == [r.source_id for r in again]
    assert all(r.source_id.startswith("RC-") for r in first)


def test_database_round_trip_keeps_records_and_snapshot(tmp_path: Path) -> None:
    records = build_recalls([ROW])
    write_recalls(tmp_path / "r.sqlite", records, snapshot="20261229")
    assert read_recalls(tmp_path / "r.sqlite") == (records, "20261229")


def test_writing_twice_gives_identical_bytes(tmp_path: Path) -> None:
    records = build_recalls([ROW, {**ROW, "MAKE_NO": "A002"}])
    write_recalls(tmp_path / "a.sqlite", records, snapshot="20261229")
    write_recalls(tmp_path / "b.sqlite", records, snapshot="20261229")
    assert (tmp_path / "a.sqlite").read_bytes() == (tmp_path / "b.sqlite").read_bytes()


def test_newer_recall_snapshot_does_not_move_the_build_snapshot(tmp_path: Path) -> None:
    # 회수 원본은 성분 원본보다 자주 받는다. 그 날짜를 DB 빌드 기준일로 삼으면 성분 원본이 없다.
    for relative in (
        "data_go_kr/20261215/ingredients/p0001_n500.json",
        "data_go_kr/20261229/recalls/p0001_n500.json",
    ):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({}), encoding="utf-8")
    manifest = build_manifest(tmp_path)
    assert "15106958" in manifest[1].source
    assert latest_snapshot(manifest) == "20261215"
