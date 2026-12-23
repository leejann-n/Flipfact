"""반응 기록에서 의심 성분 후보를 추린다 (ADR-045, docs/REACTION_ANALYSIS.md)."""

from flipfact.normalize.models import MatchResult
from flipfact.personalize.reaction import find_suspects
from flipfact.personalize.wardrobe import AnalyzedProduct, Product, ProductType, Token


def token(name: str, *, uncertain: bool = False, alternatives: tuple[str, ...] = ()) -> Token:
    match = MatchResult(
        raw=name,
        ingredient_id=f"ing_{name}",
        stage="exact",
        score=1.0,
        is_uncertain=uncertain,
        alternative_ids=alternatives,
    )
    return Token(name, match)


def item(pid: str, reaction: str, *tokens: Token) -> AnalyzedProduct:
    product = Product(
        id=pid,
        name=pid,
        product_type=ProductType.OTHER,
        ingredients=[t.text for t in tokens],
        reaction=reaction,
    )
    return AnalyzedProduct(product, list(tokens))


def same(a: str, b: str) -> bool:
    return a == b


def names(result) -> list[str]:  # type: ignore[no-untyped-def]
    return [c.name for c in result.candidates]


T1 = item("t1", "trouble", token("A"), token("water"), token("B"))
T2 = item("t2", "trouble", token("A"), token("water"))
OK = item("ok1", "ok", token("water"), token("C"))


def test_common_in_trouble_absent_in_ok() -> None:
    result = find_suspects([T1, T2, OK], same)
    assert result.status == "ok" and names(result) == ["A"]
    assert (result.candidates[0].trouble_count, result.candidates[0].trouble_total) == (2, 2)


def test_one_trouble() -> None:
    assert find_suspects([T1, OK], same).status == "need_more_trouble"


def test_no_ok_product() -> None:
    result = find_suspects([T1, T2], same)
    assert result.status == "need_ok" and not result.candidates


def test_nothing_left() -> None:
    all_in_ok = item("ok2", "ok", token("A"), token("water"), token("B"))
    assert find_suspects([T1, T2, all_in_ok], same).status == "none_found"


def test_same_product_twice_counts_once() -> None:
    copy = item("t1-again", "trouble", *T1.tokens)
    assert find_suspects([T1, copy, OK], same).status == "need_more_trouble"


def test_unrecorded_products_ignored() -> None:
    unrecorded = AnalyzedProduct(OK.product.model_copy(update={"reaction": None}), [token("A")])
    assert names(find_suspects([T1, T2, OK, unrecorded], same)) == ["A"]


def test_uncertain_tokens_counted_not_used() -> None:
    t1 = item("u1", "trouble", token("X", uncertain=True), token("A"))
    t2 = item("u2", "trouble", token("X", uncertain=True), token("A"), token("B"))
    result = find_suspects([t1, t2, OK], same)
    assert names(result) == ["A"] and result.unidentified_count == 2


def test_possibly_in_ok_product_is_not_suspected() -> None:
    """괜찮았던 제품에 불확실하게라도 있을 수 있으면 "거기엔 없었다"고 말하지 않는다."""
    z = token("Z", uncertain=True, alternatives=("ing_A",))
    maybe = item("ok3", "ok", token("water"), z)
    assert find_suspects([T1, T2, maybe], same).status == "none_found"


def test_same_ingredient_by_cas() -> None:
    t2 = item("t2", "trouble", token("A-alias"), token("water"))
    result = find_suspects([T1, t2, OK], lambda a, b: a == b or {a, b} == {"ing_A", "ing_A-alias"})
    assert names(result) == ["A"]
