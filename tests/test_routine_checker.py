"""루틴 안내와 통념 체크: 규칙마다 뜨는 조건과 안 뜨는 조건을 고정한다 (ADR-045)."""

import pytest

from flipfact import config
from flipfact.normalize.models import MatchResult
from flipfact.personalize.routine_checker import TIMING_RULE_IDS, check_myths, check_routine
from flipfact.personalize.rules_loader import load_myths, load_rules
from flipfact.personalize.wardrobe import AnalyzedProduct, Product, ProductType, Token

RULES = load_rules(config.ROUTINE_RULES_PATH)
MYTHS = load_myths(config.MYTH_CHECKS_PATH, {g.id for g in RULES.groups})


class NameMatcher:
    """이름이 곧 성분 id인 가짜 정규화기. `?`로 끝나면 불확실 매칭이다."""

    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        name = raw.removesuffix("?")
        return MatchResult(
            raw=raw,
            ingredient_id=f"ing_{name}",
            stage="exact",
            score=1.0,
            is_uncertain=raw.endswith("?"),
        )


MATCHER = NameMatcher()
_ids = iter(range(10_000))


def item(kind: str, *ingredients: str, slots: tuple[str, ...] = ("am",)) -> AnalyzedProduct:
    pid = f"p{next(_ids)}"
    names = list(ingredients) or ["정제수"]
    product = Product(
        id=pid, name=pid, product_type=ProductType(kind), slots=list(slots), ingredients=names
    )
    return AnalyzedProduct(product, [Token(n, MATCHER.match(n)) for n in names])


def check(*products: AnalyzedProduct):  # type: ignore[no-untyped-def]
    return check_routine(list(products), RULES, MATCHER, same=lambda a, b: a == b)


def ids(*products: AnalyzedProduct) -> list[str]:
    return [n.rule_id for n in check(*products)]


def myths(*products: AnalyzedProduct):  # type: ignore[no-untyped-def]
    return check_myths(list(products), MYTHS, RULES, MATCHER, same=lambda a, b: a == b)


AHA, RETINOL, BHA, VITC, NIA = (
    "글라이콜릭애씨드",
    "레티놀",
    "살리실릭애씨드",
    "아스코빅애씨드",
    "나이아신아마이드",
)

FIRES = {
    "aha_sunscreen": [("leave_on_skin", AHA)],
    "depilatory_antiperspirant": [("depilatory",), ("perfume",)],
    "depilatory_soap": [("depilatory",), ("soap",)],
    "deodorant_after_hair_removal": [("deodorant",), ("depilatory_wax",)],
    "hair_dye_perm": [("hair_dye",), ("perm",)],
    "bleach_perm": [("bleach",), ("straightener",)],
    "retinol_exfoliation": [("leave_on_skin", RETINOL), ("scrub",)],
}


@pytest.mark.parametrize("rule_id", FIRES)
def test_rule_fires(rule_id: str) -> None:
    assert rule_id in ids(*(item(*spec) for spec in FIRES[rule_id]))


@pytest.mark.parametrize("rule_id", FIRES)
def test_rule_silent_when_one_side_missing(rule_id: str) -> None:
    specs = FIRES[rule_id]
    if rule_id == "aha_sunscreen":
        assert ids(item("leave_on_skin", "정제수")) == []
        return
    for spec in specs:
        assert rule_id not in ids(item(*spec))


@pytest.mark.parametrize("kind", ["rinse_off_skin", "soap", "scrub", "hair_other", "perm"])
def test_aha_rinse_off_and_hair_silent(kind: str) -> None:
    assert ids(item(kind, AHA)) == []


@pytest.mark.parametrize("kind", ["leave_on_skin", "other", "sunscreen"])
def test_aha_always_may_apply(kind: str) -> None:
    assert [n.certainty for n in check(item(kind, AHA))] == ["may_apply"]


def test_citric_acid_alone_silent() -> None:
    assert ids(item("leave_on_skin", "시트릭애씨드")) == []


def test_aha_message_is_reviewed_sentence() -> None:
    assert check(item("leave_on_skin", AHA))[0].message == (
        "AHA가 든 제품(씻어내는 제품·두발용 제품 제외)은 햇빛에 피부가 민감해질 수 있어 "
        "자외선 차단제를 함께 쓰라는 주의 문구가 있습니다. "
        "AHA가 0.5% 이하인 제품은 해당하지 않으며, 농도는 성분표로 알 수 없습니다."
    )


@pytest.mark.parametrize(("slots", "expected"), [(("am",), "있습니다"), (("pm",), "없습니다")])
def test_aha_with_sunscreen_still_shown(slots: tuple[str, ...], expected: str) -> None:
    notices = check(item("leave_on_skin", AHA), item("sunscreen", slots=slots))
    assert [n.rule_id for n in notices] == ["aha_sunscreen"]
    assert notices[0].companion_note == f"아침에 등록한 자외선 차단제가 {expected}."


def test_retinol_and_aha_in_one_product() -> None:
    one = item("leave_on_skin", RETINOL, BHA)
    notice = next(n for n in check(one) if n.rule_id == "retinol_exfoliation")
    assert notice.product_ids == [one.product.id]


def test_uncertain_ingredient_may_apply() -> None:
    notices = check(item("leave_on_skin", f"{AHA}?"))
    assert [n.certainty for n in notices] == ["may_apply"]


@pytest.mark.parametrize(
    ("rule_id", "kinds"),
    [
        ("deodorant_after_hair_removal", ("deodorant", "depilatory_wax")),
        ("hair_dye_perm", ("hair_dye", "perm")),
        ("bleach_perm", ("bleach", "perm")),
    ],
)
def test_timing_rules_are_only_may_apply(rule_id: str, kinds: tuple[str, str]) -> None:
    """사용 간격은 등록 정보로 알 수 없다 (ADR-045 결정 15)."""
    notice = next(n for n in check(*(item(k) for k in kinds)) if n.rule_id == rule_id)
    assert notice.certainty == "may_apply"


def test_timing_rule_ids_exist_in_the_rule_file() -> None:
    assert TIMING_RULE_IDS <= {r.id for r in RULES.rules}


ALL = [item(*spec) for specs in FIRES.values() for spec in specs]


def test_every_notice_has_source_and_no_reassuring_words() -> None:
    notices = check(*ALL)
    assert {n.rule_id for n in notices} == set(FIRES)
    for n in notices:
        assert n.source_url.startswith("https://") and n.source_title
        assert not any(w in n.message for w in ("안전", "괜찮", "문제없"))


# --- 통념 ---


def test_myth_message_is_exact() -> None:
    found = myths(item("leave_on_skin", VITC), item("leave_on_skin", RETINOL))
    assert found[0].message == (
        '"비타민C와 레티놀은 함께 쓰지 말아야 한다"는 이야기를 뒷받침하는 공식 근거를 '
        "찾지 못했습니다. 근거가 없다는 뜻은 아닙니다. 함께 쓰거나 언제 써야 하는지는 "
        "이 서비스가 판단하지 않습니다. (조사일 2026-12-23)"
    )
    assert found[0].searched and str(found[0].checked_on) == "2026-12-23"


def test_different_slots_only_morning_myth() -> None:
    found = myths(
        item("leave_on_skin", VITC, slots=("am",)), item("leave_on_skin", RETINOL, slots=("pm",))
    )
    assert [m.myth_id for m in found] == ["vitamin_c_morning"]


def test_niacinamide_in_one_product() -> None:
    assert "vitamin_c_niacinamide" in [
        m.myth_id for m in myths(item("leave_on_skin", VITC, NIA, slots=("pm",)))
    ]


def test_occasional_product_has_no_myth() -> None:
    assert myths(item("leave_on_skin", VITC, RETINOL, slots=())) == []


def test_myths_not_reassuring() -> None:
    for m in myths(item("leave_on_skin", VITC, RETINOL, NIA)):
        assert not any(w in m.message for w in ("안전", "괜찮", "문제없", "상관없", "써도 됩니다"))
