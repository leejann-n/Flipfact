"""검색 평가셋·지표·러너(K8) 테스트."""

from pathlib import Path

from flipfact.clients.embedding import FakeEmbeddingClient
from flipfact.eval.retrieval_gold import (
    GoldItem,
    build_gold,
    load_gold,
    split_ingredients,
    write_gold,
)
from flipfact.eval.retrieval_metrics import score_item, summarize
from flipfact.eval.retrieval_run import evaluate
from flipfact.rag.knowledge import load_knowledge
from flipfact.rag.retriever import Evidence

DOC = """\
ingredient_id: {id}
name_ko: {name}
sections:
  definition:
    - text: {name}의 정의 문장이다 {extra}.
      source_url: https://example.go.kr/{id}
      source_title: 출처
      accessed: 2026-12-15
      evidence_locator: 위치
  regulation:
    - text: {name}의 사용한도는 1%이다.
      source_url: https://law.example.kr/x
      source_title: 고시
      accessed: 2026-12-15
      evidence_locator: 별표
"""


def make_kb(tmp_path: Path, count: int) -> Path:
    for n in range(count):
        text = DOC.format(id=f"i{n:02d}", name=f"성분{n:02d}", extra="설명")
        (tmp_path / f"i{n:02d}.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def test_split_is_by_ingredient_and_deterministic() -> None:
    ids = [f"i{n}" for n in range(10)]

    a = split_ingredients(ids, seed=1)
    b = split_ingredients(list(reversed(ids)), seed=1)

    assert a == b
    assert (len(a["dev"]), len(a["test"])) == (6, 4)
    assert not set(a["dev"]) & set(a["test"])


def test_gold_keeps_ingredients_apart_and_labels_come_from_claims(tmp_path: Path) -> None:
    docs = load_knowledge(make_kb(tmp_path, 10))
    all_claims = {c.claim_id for d in docs for c in d.claims}

    items = build_gold(docs, size=10)

    dev = {i.ingredient_id for i in items if i.split == "dev"}
    test = {i.ingredient_id for i in items if i.split == "test"}
    assert dev and test and not dev & test
    for item in items:
        assert set(item.gold_claim_ids) <= all_claims
        assert all(
            c.startswith(item.ingredient_id + "/" + item.section) for c in item.gold_claim_ids
        )
    assert build_gold(docs, size=10) == items  # 같은 입력이면 같은 평가셋


def test_gold_files_roundtrip(tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    kb.mkdir()
    items = build_gold(load_knowledge(make_kb(kb, 10)), size=10)
    write_gold(items, tmp_path / "eval")

    assert load_gold(tmp_path / "eval", "dev") == [i for i in items if i.split == "dev"]


def evidence(chunk_id: str, claims: list[str]) -> Evidence:
    return Evidence(
        chunk_id=chunk_id,
        ingredient_id="i",
        section="s",
        text="t",
        claim_ids=claims,
        source_urls=["https://x"],
        score=1.0,
    )


ITEM = GoldItem(
    item_id="dev-000",
    split="dev",
    ingredient_id="i",
    section="regulation",
    query="q",
    gold_claim_ids=["c1", "c2"],
)


def test_metrics_hit_recall_and_mrr() -> None:
    top = [evidence("a", ["x"]), evidence("b", ["c1"]), evidence("c", ["c2"])]

    score = score_item(ITEM, top, (1, 3))

    assert score.hit == {1: 0.0, 3: 1.0}
    assert score.recall == {1: 0.0, 3: 1.0}
    assert score.reciprocal_rank == 0.5
    assert score_item(ITEM, [], (1, 3)).reciprocal_rank == 0.0


def test_summarize_averages() -> None:
    a = score_item(ITEM, [evidence("b", ["c1"])], (1,))
    b = score_item(ITEM, [evidence("a", ["x"])], (1,))

    result = summarize([a, b], (1,))

    assert result == {"n": 2.0, "hit@1": 0.5, "recall@1": 0.25, "mrr": 0.5}


def test_evaluate_filter_is_never_worse_on_ingredient_confusion(tmp_path: Path) -> None:
    kb = make_kb(tmp_path, 10)
    items = build_gold(load_knowledge(kb), size=10)
    embedder = FakeEmbeddingClient()

    filtered = evaluate(items, embedder, "section", use_filter=True, directory=kb)
    unfiltered = evaluate(items, embedder, "section", use_filter=False, directory=kb)

    assert filtered["hit@3"] == 1.0  # 성분을 알면 그 성분 chunk 안에서 찾는다
    assert filtered["hit@3"] >= unfiltered["hit@3"]


def test_extra_gold_keeps_base_split_and_labels(tmp_path: Path) -> None:
    from flipfact.eval.retrieval_gold import build_extra_gold, load_gold, write_extra_gold

    kb = tmp_path / "kb"
    kb.mkdir()
    docs = load_knowledge(make_kb(kb, 10))
    base = build_gold(docs, size=10)

    extras = build_extra_gold(docs, base, abstain_size=5)

    by_base = {(i.ingredient_id, i.section): i for i in base}
    paraphrases = [i for i in extras if i.kind == "paraphrase"]
    assert len(paraphrases) == len(base)
    for item in paraphrases:  # 정답은 기존과 같고 질문만 다르다
        original = by_base[(item.ingredient_id, item.section)]
        assert (item.split, item.gold_claim_ids) == (original.split, original.gold_claim_ids)
        assert item.query != original.query
    abstains = [i for i in extras if i.kind == "abstain"]
    assert len(abstains) == 5 and all(i.expect_abstain and not i.gold_claim_ids for i in abstains)
    for item in abstains:  # 지식이 실제로 없는 섹션만 묻는다
        assert not {d.ingredient_id: d for d in docs}[item.ingredient_id].section_claims(
            item.section
        )
    dev_ids = {i.ingredient_id for i in extras if i.split == "dev"}
    test_ids = {i.ingredient_id for i in extras if i.split == "test"}
    assert not dev_ids & test_ids  # 새 문항도 성분 단위 분할을 따른다
    assert build_extra_gold(docs, base, abstain_size=5) == extras

    write_gold(base, tmp_path / "eval")
    write_extra_gold(extras, tmp_path / "eval")
    assert load_gold(tmp_path / "eval", "dev") == [i for i in base if i.split == "dev"]
    both = load_gold(tmp_path / "eval", "dev", include_extra=True)
    assert len(both) == len([i for i in base + extras if i.split == "dev"])


def test_abstain_counts_any_evidence_as_failure_and_router_enables_abstention(
    tmp_path: Path,
) -> None:
    kb = make_kb(tmp_path, 10)
    docs = load_knowledge(kb)
    abstain = [
        GoldItem(
            item_id="a",
            split="dev",
            ingredient_id="i00",
            section="skin_fit",
            query="성분00은 지성 피부에 써도 괜찮아?",
            gold_claim_ids=[],
            kind="abstain",
            expect_abstain=True,
        )
    ]
    embedder = FakeEmbeddingClient()
    assert docs  # 문서가 있는 성분이다

    without_router = evaluate(abstain, embedder, "section", use_filter=True, directory=kb)
    with_router = evaluate(abstain, embedder, "section", use_filter=True, route=True, directory=kb)

    assert without_router["abstain_accuracy"] == 0.0  # 다른 섹션 근거를 가져오면 실패다
    assert with_router["abstain_accuracy"] == 1.0
