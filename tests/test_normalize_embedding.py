import sqlite3

import numpy as np
import pytest

from flipfact.clients.embedding import FakeEmbeddingClient
from flipfact.normalize.embedding import EmbeddingMatcher, build_index
from flipfact.normalize.master import MasterTable


@pytest.fixture
def master(tmp_path) -> MasterTable:
    db = tmp_path / "m.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("create table ingredients (id text, name_ko text, name_inci text)")
    conn.execute("create table ingredient_aliases (ingredient_id text, alias text)")
    conn.executemany(
        "insert into ingredients values (?, ?, ?)",
        [
            ("ing_h", "소듐하이알루로네이트", "Sodium Hyaluronate"),
            ("ing_n", "나이아신아마이드", "Niacinamide"),
            ("ing_c", "프루너스다비디아나꽃추출물", "Prunus Davidiana Flower Extract"),
        ],
    )
    conn.commit()
    conn.close()
    return MasterTable(db)


def matcher(master, threshold=0.5, cache=None) -> EmbeddingMatcher:
    return EmbeddingMatcher(master, FakeEmbeddingClient(), threshold, cache)


def test_similar_text_is_matched_with_its_cosine_score(master) -> None:
    result = matcher(master).match("Prunus Davidiana Flower Extrac")
    assert result is not None
    assert (result.ingredient_id, result.stage) == ("ing_c", "embedding")
    assert 0.5 <= result.score <= 1.0


def test_below_threshold_is_not_matched(master) -> None:
    assert matcher(master, threshold=0.9).match("전혀 다른 문자열 qzx") is None


def test_empty_key_is_not_matched(master) -> None:
    assert matcher(master, threshold=0.0).match("---") is None


def test_score_just_above_threshold_is_uncertain(master) -> None:
    near = matcher(master, threshold=0.5).match("Prunus Davidiana Flower")
    assert near is not None
    assert near.is_uncertain == (near.score < 0.5 + 0.03)


def test_index_is_cached_and_reused(master, tmp_path) -> None:
    cache = tmp_path / "cache"
    keys1, m1 = build_index(master, FakeEmbeddingClient(), cache)
    assert list(cache.glob("fake_*.npy"))

    class Exploding(FakeEmbeddingClient):
        def encode(self, texts, kind):  # 캐시가 있으면 다시 인코딩하지 않는다
            raise AssertionError("encode가 불렸다")

    keys2, m2 = build_index(master, Exploding(), cache)
    assert keys1 == keys2 and np.array_equal(m1, m2)


def test_fake_client_vectors_are_unit_length_and_similar_for_similar_text() -> None:
    client = FakeEmbeddingClient()
    a, b, c = client.encode(["glycerin", "glycerine", "qqqzzz"], "query")
    assert np.linalg.norm(a) == pytest.approx(1.0, abs=1e-5)
    assert a @ b > a @ c


def test_unknown_real_model_name_is_rejected_before_any_download() -> None:
    from flipfact.clients.embedding import SentenceTransformerClient

    with pytest.raises(ValueError, match="모르는 임베딩 모델"):
        SentenceTransformerClient("nope")
