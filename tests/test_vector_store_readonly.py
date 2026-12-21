"""ChromaVectorStore 읽기 모드 테스트: 원본 폴더는 열고 읽는 것만으로도 바뀌지 않아야 한다.

배경(Phase 07 U7): Chroma는 열거나 색인을 읽을 때 자기 파일을 다시 쓴다. 그래서 읽기 모드는
원본 대신 임시 복사본을 연다. 실제 ChromaDB를 쓰고 임베딩은 직접 만든 작은 벡터를 쓴다.
"""

import hashlib
from pathlib import Path

import numpy as np
import pytest

from flipfact.clients.vector_store import ChromaVectorStore, ReadOnlyStoreError

DIM = 8
COLLECTION = "readonly_test"


def _vec(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=DIM)
    return v / np.linalg.norm(v)


def _build(path: Path, n: int = 6) -> None:
    """쓰기 모드로 색인을 만들고 닫는다."""
    store = ChromaVectorStore(path, COLLECTION, writable=True)
    store.add(
        [f"c{i}" for i in range(n)],
        np.stack([_vec(i) for i in range(n)]),
        [f"문서 {i}" for i in range(n)],
        [{"ingredient_id": "i1" if i % 2 else "i2", "section": "regulation"} for i in range(n)],
    )
    store.close()


def _hashes(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture
def built(tmp_path: Path) -> Path:
    path = tmp_path / "chroma"
    _build(path)
    return path


def _use(store: ChromaVectorStore) -> list[str]:
    """실제 서비스가 하는 일: 개수를 세고, 필터로 조회한다."""
    assert store.count() == 6
    return [h.id for h in store.query(_vec(1), 3, {"ingredient_id": "i1"})]


def test_control_opening_the_original_directly_does_change_its_files(built: Path) -> None:
    """대조군: 원본을 직접 열면 읽기만 해도 파일이 바뀐다(이 전제가 깨지면 아래 테스트는 무의미)."""
    before = _hashes(built)
    store = ChromaVectorStore(built, COLLECTION, writable=True)
    _use(store)
    store.close()
    assert _hashes(built) != before


def test_read_mode_leaves_the_original_files_untouched(built: Path) -> None:
    before = _hashes(built)
    store = ChromaVectorStore(built, COLLECTION)
    _use(store)
    store.close()
    assert _hashes(built) == before


def test_read_mode_leaves_the_original_untouched_even_without_close(built: Path) -> None:
    before = _hashes(built)
    store = ChromaVectorStore(built, COLLECTION)
    _use(store)
    assert _hashes(built) == before  # 열려 있는 동안에도 같다
    store.close()


def test_read_mode_is_the_default(built: Path) -> None:
    before = _hashes(built)
    store = ChromaVectorStore(built, COLLECTION)  # writable을 주지 않았다
    _use(store)
    store.close()
    assert _hashes(built) == before


def test_read_mode_returns_the_same_hits_as_the_original(built: Path) -> None:
    reader = ChromaVectorStore(built, COLLECTION)
    writer = ChromaVectorStore(built, COLLECTION, writable=True)
    for where in (None, {"ingredient_id": "i1"}, {"ingredient_id": "i2", "section": "regulation"}):
        a = reader.query(_vec(3), 4, where)
        b = writer.query(_vec(3), 4, where)
        assert [(h.id, round(h.score, 6)) for h in a] == [(h.id, round(h.score, 6)) for h in b]
    reader.close()
    writer.close()


def test_read_mode_works_on_a_copy_not_on_the_original_path(built: Path) -> None:
    store = ChromaVectorStore(built, COLLECTION)
    assert store.working_dir != built
    assert not store.working_dir.is_relative_to(built)
    store.close()


def test_write_mode_works_directly_on_the_given_path(tmp_path: Path) -> None:
    store = ChromaVectorStore(tmp_path / "w", COLLECTION, writable=True)
    assert store.working_dir == tmp_path / "w"
    store.close()


def test_read_mode_cannot_write(built: Path) -> None:
    store = ChromaVectorStore(built, COLLECTION)
    with pytest.raises(ReadOnlyStoreError):
        store.add(["x"], np.stack([_vec(9)]), ["문서"], [{"ingredient_id": "i1"}])
    with pytest.raises(ReadOnlyStoreError):
        store.reset()
    assert store.count() == 6  # 막힌 쓰기는 아무것도 바꾸지 않았다
    store.close()


def test_write_mode_persists_for_later_readers(built: Path) -> None:
    store = ChromaVectorStore(built, COLLECTION, writable=True)
    store.add(["extra"], np.stack([_vec(7)]), ["추가"], [{"ingredient_id": "i9"}])
    store.close()
    reader = ChromaVectorStore(built, COLLECTION)
    assert reader.count() == 7
    reader.close()


def test_two_readers_at_once_use_separate_copies(built: Path) -> None:
    a = ChromaVectorStore(built, COLLECTION)
    b = ChromaVectorStore(built, COLLECTION)
    assert a.working_dir != b.working_dir
    assert _use(a) == _use(b)
    a.close()
    assert b.count() == 6  # 하나를 닫아도 다른 하나는 영향이 없다
    b.close()


def test_close_removes_the_temporary_copy(built: Path) -> None:
    store = ChromaVectorStore(built, COLLECTION)
    _use(store)
    copy = store.working_dir
    assert copy.exists()
    store.close()
    assert not copy.exists()


def test_close_is_safe_to_call_twice(built: Path) -> None:
    store = ChromaVectorStore(built, COLLECTION)
    store.close()
    store.close()


def test_read_mode_on_a_missing_path_creates_nothing_there(tmp_path: Path) -> None:
    missing = tmp_path / "nope"
    store = ChromaVectorStore(missing, COLLECTION)
    assert store.count() == 0
    assert store.query(_vec(1), 3) == []
    store.close()
    assert not missing.exists()  # 예전에는 읽으려고 열기만 해도 폴더가 생겼다


def test_temporary_copy_is_removed_when_the_process_exits_without_close(built: Path) -> None:
    """서버는 저장소를 닫지 않고 끝난다. 그래도 임시 복사본이 남지 않아야 한다."""
    import subprocess
    import sys

    code = (
        "import sys, pathlib\n"
        "from flipfact.clients.vector_store import ChromaVectorStore\n"
        f"s = ChromaVectorStore(pathlib.Path(r'{built}'), '{COLLECTION}')\n"
        "s.count()\n"
        "print(s.working_dir)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, encoding="utf-8"
    )
    leftover = Path(done.stdout.strip().splitlines()[-1])
    assert not leftover.exists(), f"임시 복사본이 남았다: {leftover}"


def test_read_mode_works_when_the_original_is_read_only(built: Path) -> None:
    """원본이 읽기 전용이어도(잠가 둔 백업, 읽기 전용으로 설치된 번들) 열 수 있어야 한다."""
    import os
    import stat

    def lock(root: Path, locked: bool) -> None:
        # 디렉터리는 쓰기 권한을 먼저 풀어야 안의 파일 권한을 바꿀 수 있다
        for dirpath, _dirs, files in os.walk(root):
            os.chmod(dirpath, 0o755)
            for name in files:
                mode = stat.S_IREAD if locked else stat.S_IREAD | stat.S_IWRITE
                os.chmod(os.path.join(dirpath, name), mode)
        if locked:
            for dirpath, _dirs, _files in os.walk(root, topdown=False):
                os.chmod(dirpath, 0o555)

    before = _hashes(built)
    lock(built, True)
    try:
        store = ChromaVectorStore(built, COLLECTION)
        assert _use(store)
        store.close()
        assert _hashes(built) == before
    finally:
        lock(built, False)
