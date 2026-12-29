"""배포 번들 테스트용 가짜 `data/processed`. 실제 데이터는 쓰지 않는다."""

import sqlite3
from pathlib import Path

import numpy as np

from flipfact import config
from flipfact.ingest.recalls import RecallRecord, write_recalls
from flipfact.normalize.embedding import cache_file_name
from flipfact.normalize.master import MasterTable

MODEL = "multilingual-e5-small"
SNAPSHOT = "20261215"
RECALL_SNAPSHOT = "20261229"
NOTICE_TEXT = "# 출처와 라이선스\n테스트용 출처 파일이다.\n"


def make_notice(root: Path) -> Path:
    """번들에 넣을 출처·라이선스 파일(테스트용)."""
    root.mkdir(parents=True, exist_ok=True)
    path = root / "ATTRIBUTION.md"
    path.write_bytes(NOTICE_TEXT.encode("utf-8"))  # write_text는 Windows에서 줄바꿈을 바꾼다
    return path


def make_source(
    root: Path,
    *,
    extra_table: str | None = None,
    drop_table: str | None = None,
    stale_matrix: bool = False,
) -> Path:
    """런타임이 읽는 파일 + 번들에 들어가면 안 되는 파일(미끼)을 함께 만든다."""
    root.mkdir(parents=True, exist_ok=True)
    db = root / "flipfact.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("create table ingredients (id text primary key, name_ko text, name_inci text)")
    conn.execute("create table ingredient_aliases (ingredient_id text, alias text)")
    conn.execute("create table build_meta (key text primary key, value text)")
    for table in config.BUNDLE_ALLOWED_TABLES - {"ingredients", "ingredient_aliases", "build_meta"}:
        conn.execute(f"create table {table} (x text)")
    conn.executemany(
        "insert into ingredients values (?,?,?)",
        [("ing_1", "정제수", "Water"), ("ing_2", "글리세린", "Glycerin")],
    )
    conn.execute("insert into ingredient_aliases values ('ing_1', '물')")
    conn.executemany(
        "insert into build_meta values (?,?)",
        [
            ("snapshot", SNAPSHOT),
            ("effective_date", "2026-03-18"),
            ("notice_no", "식품의약품안전처고시 제2026-19호"),
        ],
    )
    if extra_table:
        conn.execute(f"create table {extra_table} (x text)")
    if drop_table:
        conn.execute(f"drop table {drop_table}")
    conn.commit()
    conn.close()

    embeddings = root / "embeddings"
    embeddings.mkdir()
    name = cache_file_name(MODEL, list(MasterTable(db).by_key))
    if stale_matrix:
        name = f"{MODEL}_000000000000.npy"
    np.save(embeddings / name, np.arange(6, dtype=np.float32).reshape(3, 2))

    chroma = root / "chroma"
    (chroma / "seg-1").mkdir(parents=True)
    (chroma / "chroma.sqlite3").write_bytes(b"chroma-db")
    (chroma / "seg-1" / "data_level0.bin").write_bytes(b"vectors")

    record = RecallRecord(
        source_id="recall:1",
        company="가상업체",
        item_name="가상크림",
        reason="자진회수",
        command_date="20260101",
        open_end_date="20290101",
        make_no="A1",
        note="",
    )
    write_recalls(root / "recalls.sqlite", [record], snapshot=RECALL_SNAPSHOT)

    # 번들에 들어가면 안 되는 것들
    np.save(embeddings / "bge-m3_aaaaaaaaaaaa.npy", np.zeros((2, 2), dtype=np.float32))
    (root / "llm_calls.jsonl").write_text("사용자 입력이 담길 수 있다\n", encoding="utf-8")
    (root / "ocr_candidates.json").write_text("{}", encoding="utf-8")
    return root
