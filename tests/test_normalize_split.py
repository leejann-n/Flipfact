from flipfact.eval.normalize_split import brand_of, split_products
from flipfact.ingest.products import ProductRecord


def make(pid: str, language: str, brand: str) -> ProductRecord:
    category = (
        f"샴푸(이름 기반 추정, {brand})" if language == "ko" else "shampoos(사이트 카테고리: Hair)"
    )
    return ProductRecord(
        product_id=pid,
        category=category,
        source_url="https://example.com",
        accessed="2026-12-15",
        language=language,
        name=pid,
        raw_text="정제수, 글리세린",
    )


RECORDS = [make(f"ko-{i:03d}", "ko", "A" if i < 6 else "B") for i in range(10)] + [
    make(f"en-{i:03d}", "en", "") for i in range(5)
]


def test_brand_is_read_from_category() -> None:
    assert brand_of(make("ko-001", "ko", "이니스프리")) == "이니스프리"
    assert brand_of(make("en-001", "en", "")) == "en"


def test_no_product_is_in_both_splits_and_all_are_assigned() -> None:
    dev, test = split_products(RECORDS, set())
    assert not set(dev) & set(test)
    assert set(dev) | set(test) == {r.product_id for r in RECORDS}


def test_every_stratum_appears_in_both_splits() -> None:
    dev, test = split_products(RECORDS, set())
    for prefix_ids in (
        {r.product_id for r in RECORDS if brand_of(r) == "A"},
        {r.product_id for r in RECORDS if brand_of(r) == "B"},
        {r.product_id for r in RECORDS if r.language == "en"},
    ):
        assert prefix_ids & set(dev)
        assert prefix_ids & set(test)


def test_split_is_deterministic_and_seed_dependent() -> None:
    assert split_products(RECORDS, set()) == split_products(RECORDS, set())
    assert split_products(RECORDS, set(), seed=1) != split_products(RECORDS, set(), seed=2)


def test_excluded_products_are_in_neither_split() -> None:
    dev, test = split_products(RECORDS, {"ko-000", "en-000"})
    assert "ko-000" not in dev + test and "en-000" not in dev + test
