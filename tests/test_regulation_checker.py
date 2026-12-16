"""규정 검사(checker) 테스트. 규칙 이름은 실제 별표 항목의 표기를 옮긴 작은 입력이다."""

import csv
from pathlib import Path

import pytest

from flipfact.normalize.models import MatchResult
from flipfact.regulation.checker import RESTRICTED_NOTE, RuleChecker
from flipfact.regulation.families import load_families
from flipfact.regulation.index import RuleRecord
from flipfact.regulation.models import TokenInput
from flipfact.regulation.salts import parse_salt_words

NOTICE = "식품의약품안전처고시 제2026-19호"


def rule(rid, name, annex, seq, **kwargs) -> RuleRecord:  # type: ignore[no-untyped-def]
    return RuleRecord(
        id=rid,
        source_id=f"{NOTICE} 별표 {annex} #{seq}",
        law_name="화장품 안전기준 등에 관한 규정",
        notice_no=NOTICE,
        effective_date="2026-03-18",
        annex=annex,
        category="" if annex == 1 else "기타",
        seq=seq,
        name=name,
        name_lines=[name],
        **kwargs,
    )


RULES = [
    rule(
        "a1-all-0004", "구아네티딘 및 그 염류", 1, 4, chemical_names=["구아네티딘"], cas=["55-65-2"]
    ),
    rule(
        "a1-all-0523",
        "p-아미노페놀",
        1,
        523,
        footnote_marks=["1"],
        footnote_texts=["염모제 기준에 적합하면 제외"],
    ),
    rule(
        "a2-보존제-0057",
        "메칠파라벤",
        2,
        57,
        cas=["99-76-3"],
        limit_raw="0.4%",
        limit_percent=0.4,
        note_raw="기타 제품에는 사용금지",
    ),
    rule("a2-기타-0011", "로즈 케톤-3", 2, 11, limit_raw="0.02%", limit_percent=0.02),
    rule("a2-기타-0012", "로즈 케톤-4", 2, 12, limit_raw="0.02%", limit_percent=0.02),
]
SALTS = ["소듐", "포타슘", "설페이트", "클로라이드"]
MASTER_CAS = {"m-glycerin": ["56-81-5"], "m-paraben": ["99-76-3"], "m-other": ["55-65-2"]}


@pytest.fixture
def checker(tmp_path: Path) -> RuleChecker:
    path = tmp_path / "families.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["family_alias", "member_rule_id", "source_id", "note"])
        for rid, seq in (("a2-기타-0011", 11), ("a2-기타-0012", 12)):
            writer.writerow(["rose ketones", rid, f"{NOTICE} 별표 2 #{seq}", "계열명"])
    families = load_families(path, rules=RULES)
    return RuleChecker(RULES, families=families, salt_words=SALTS, master_cas=MASTER_CAS)


@pytest.fixture
def flag_checker(checker: RuleChecker) -> RuleChecker:
    """`flag` 정책(불확실한 정규화도 possible로 판정). 기본 정책 `ignore`와 비교하는 용도다."""
    return RuleChecker(
        RULES,
        families=checker._families,
        salt_words=SALTS,
        master_cas=MASTER_CAS,
        uncertain_matches="flag",
    )


def check_one(checker: RuleChecker, raw: str, **kwargs):  # type: ignore[no-untyped-def]
    (result,) = checker.check([TokenInput(raw=raw, **kwargs)]).tokens
    return result


def test_prohibited_by_name_carries_source_and_footnote(checker: RuleChecker) -> None:
    result = check_one(checker, "p-아미노페놀")

    (violation,) = result.violations
    # 각주로 예외를 둔 금지 항목은 조건부다. 확인된 금지로 말하지 않는다.
    assert (result.status, violation.type, violation.matched_by) == (
        "conditional",
        "prohibited",
        "name",
    )
    assert violation.conditional and "염모제 기준에 적합하면 제외" in (
        violation.condition_text or ""
    )
    assert violation.source_id == f"{NOTICE} 별표 1 #523"
    assert (violation.law_name, violation.notice_no, violation.effective_date) == (
        "화장품 안전기준 등에 관한 규정",
        NOTICE,
        "2026-03-18",
    )
    assert violation.footnotes == ("염모제 기준에 적합하면 제외",)


def test_restricted_states_that_amount_cannot_be_checked(checker: RuleChecker) -> None:
    (violation,) = check_one(checker, "메칠파라벤").violations

    assert violation.type == "restricted"
    assert (violation.limit_raw, violation.limit_percent) == ("0.4%", 0.4)
    assert violation.condition == "기타 제품에는 사용금지"
    assert violation.uncertainty is not None
    assert RESTRICTED_NOTE in violation.uncertainty


def test_current_spelling_of_legacy_annex_name_is_found(checker: RuleChecker) -> None:
    result = check_one(checker, "메틸파라벤")

    assert result.status == "confirmed"
    assert "variant" in result.violations[0].matched_detail


def test_label_name_without_space_matches_annex_name_with_space(checker: RuleChecker) -> None:
    result = check_one(checker, "로즈케톤-3")

    assert [v.rule_id for v in result.violations] == ["a2-기타-0011"]
    assert result.status == "confirmed"


def test_family_name_is_possible_for_every_member_never_confirmed(checker: RuleChecker) -> None:
    result = check_one(checker, "rose ketones")

    assert result.status == "possible"
    assert [v.rule_id for v in result.violations] == ["a2-기타-0011", "a2-기타-0012"]
    assert {v.matched_by for v in result.violations} == {"family"}
    assert all(v.uncertainty and "계열명" in v.uncertainty for v in result.violations)


def test_group_base_name_is_confirmed(checker: RuleChecker) -> None:
    result = check_one(checker, "구아네티딘")

    assert result.status == "confirmed"
    assert {v.rule_id for v in result.violations} == {"a1-all-0004"}


@pytest.mark.parametrize(
    "raw", ["소듐구아네티딘", "구아네티딘설페이트", "다이소듐구아네티딘", "구아네티딘 클로라이드"]
)
def test_salt_form_of_group_is_possible(checker: RuleChecker, raw: str) -> None:
    result = check_one(checker, raw)

    assert result.status == "possible"
    assert {v.matched_by for v in result.violations} == {"group_salt"}


def test_salt_route_does_not_apply_to_non_group_rules(checker: RuleChecker) -> None:
    assert (
        check_one(checker, "소듐메틸파라벤").status == "no_hit"
    )  # 메칠파라벤은 군 표기 항목이 아니다


def test_cas_in_token_text_is_confirmed(checker: RuleChecker) -> None:
    result = check_one(checker, "Methylparaben (99-76-3)")

    assert result.status == "confirmed"
    assert result.violations[0].matched_by == "cas"


def test_normalization_cas_is_confirmed_when_certain_and_possible_when_uncertain(
    checker: RuleChecker, flag_checker: RuleChecker
) -> None:
    certain = check_one(
        checker,
        "파라벤류",
        match=MatchResult(raw="x", ingredient_id="m-paraben", stage="exact", score=1.0),
    )
    uncertain = check_one(
        flag_checker,
        "파라벤류",
        match=MatchResult(
            raw="x", ingredient_id="m-paraben", stage="fuzzy", score=0.9, is_uncertain=True
        ),
    )

    assert (certain.status, certain.violations[0].matched_by) == ("confirmed", "normalization_cas")
    assert uncertain.status == "possible"
    assert uncertain.violations[0].uncertainty and "불확실" in uncertain.violations[0].uncertainty


def test_alternative_candidates_of_ambiguous_match_are_possible(flag_checker: RuleChecker) -> None:
    match = MatchResult(
        raw="x", ingredient_id="m-glycerin", stage="exact", score=1.0, alternative_ids=("m-other",)
    )

    result = check_one(flag_checker, "모호한이름", match=match)

    assert result.status == "possible"
    assert [v.rule_id for v in result.violations] == ["a1-all-0004"]


def test_default_policy_ignores_uncertain_matches_but_reports_them_with_candidates() -> None:
    """ADR-012: 불확실한 정규화는 판정에 쓰지 않되, 검사하지 못한 토큰으로 후보와 함께 보고한다."""
    checker = RuleChecker(RULES, master_cas=MASTER_CAS, master_names={"m-paraben": "메틸파라벤"})
    uncertain = MatchResult(
        raw="x",
        ingredient_id="m-paraben",
        stage="fuzzy",
        score=0.9,
        is_uncertain=True,
        alternative_ids=("m-other",),
    )
    certain = MatchResult(raw="x", ingredient_id="m-paraben", stage="exact", score=1.0)

    result = check_one(checker, "파라벤류", match=uncertain)

    assert (result.status, result.violations) == ("unchecked", [])  # 판정하지 않는다
    assert result.reason and "불확실" in result.reason
    assert result.candidates == ["메틸파라벤", "m-other"]  # 이름을 모르면 id를 그대로 보여 준다
    assert check_one(checker, "파라벤류", match=certain).status == "confirmed"
    assert (
        "검사하지 못한 토큰 1개"
        in checker.check([TokenInput(raw="파라벤류", match=uncertain)]).summary()
    )


def test_ignore_policy_still_uses_name_hits_for_uncertain_tokens() -> None:
    """불확실한 정규화를 버려도 원문 이름이 별표에 있으면 그 판정은 남는다(이름 경로는 별개다)."""
    checker = RuleChecker(RULES, master_cas=MASTER_CAS)
    uncertain = MatchResult(
        raw="x", ingredient_id="m-water", stage="fuzzy", score=0.9, is_uncertain=True
    )

    assert check_one(checker, "구아네티딘", match=uncertain).status == "confirmed"


def test_ignore_policy_does_not_mark_unmatched_tokens_unchecked() -> None:
    checker = RuleChecker(RULES)
    none = MatchResult(raw="x", ingredient_id=None, stage="none", score=0.0)

    assert check_one(checker, "미지의성분", match=none).status == "no_hit"


def test_parse_error_is_unchecked_not_clear(checker: RuleChecker) -> None:
    result = check_one(checker, "메칠파라벤 300ppm 함유 문구", parse_error=True)

    assert (result.status, result.reason, result.violations) == ("unchecked", "parse_error", [])


def test_no_hit_reports_whether_ingredient_was_identified(checker: RuleChecker) -> None:
    identified = MatchResult(raw="x", ingredient_id="m-water", stage="exact", score=1.0)
    unidentified = MatchResult(raw="x", ingredient_id=None, stage="none", score=0.0)

    assert check_one(checker, "정제수").identified is None
    assert check_one(checker, "정제수", match=identified).identified is True
    assert check_one(checker, "미지의성분", match=unidentified).identified is False


def test_summary_never_claims_absence_of_banned_ingredients(checker: RuleChecker) -> None:
    report = checker.check(
        [
            TokenInput(raw="정제수"),
            TokenInput(raw="구아네티딘"),
            TokenInput(raw="rose ketones"),
            TokenInput(raw="깨진 토큰", parse_error=True),
        ]
    )

    summary = report.summary()

    assert "확인된 금지·제한 성분 토큰 1개" in summary
    assert "해당 가능성 1개" in summary
    assert "검사하지 못한 토큰 1개" in summary
    assert "안전하다는 뜻은 아니다" in summary
    assert "금지 성분 없음" not in summary


def test_result_order_and_content_are_deterministic(checker: RuleChecker) -> None:
    tokens = [
        TokenInput(raw="rose ketones"),
        TokenInput(raw="p-아미노페놀"),
        TokenInput(raw="정제수"),
    ]

    first = checker.check(tokens).model_dump()
    second = checker.check(tokens).model_dump()

    assert first == second
    assert [t["raw"] for t in first["tokens"]] == ["rose ketones", "p-아미노페놀", "정제수"]


def test_parse_salt_words_from_annex_definitions() -> None:
    example = "2. 염류의 예 : 소듐, 포타슘, 칼슘, 에탄올아민, 클로라이드, 베타인 등"
    typed = "3. 염류 : 양이온염으로 소듐, 암모늄 및 에탄올아민, 음이온염으로 클로라이드, 아세테이트"

    assert parse_salt_words(example) == [
        "소듐",
        "포타슘",
        "칼슘",
        "에탄올아민",
        "클로라이드",
        "베타인",
    ]
    assert parse_salt_words(typed) == ["소듐", "암모늄", "에탄올아민", "클로라이드", "아세테이트"]


def test_identifier_in_trailing_parenthesis_does_not_hide_the_name(checker: RuleChecker) -> None:
    # 실제 test 제품의 `티타늄디옥사이드 (CI 77891)` 형태: 같은 성분의 다른 식별자가 괄호로 붙는다
    result = check_one(checker, "메칠파라벤 (CI 00000)")

    assert result.status == "confirmed"
    assert result.violations[0].rule_id == "a2-보존제-0057"


def test_english_inci_is_found_through_master_standard_name() -> None:
    checker = RuleChecker(RULES, master_names={"m-paraben": "메틸파라벤"}, uncertain_matches="flag")
    certain = MatchResult(raw="Methylparaben", ingredient_id="m-paraben", stage="exact", score=1.0)
    uncertain = MatchResult(
        raw="Methylparaben", ingredient_id="m-paraben", stage="fuzzy", score=0.9, is_uncertain=True
    )

    assert check_one(checker, "Methylparaben").status == "no_hit"  # 정규화 결과가 없으면 못 찾는다
    found = check_one(checker, "Methylparaben", match=certain)
    assert (found.status, found.violations[0].matched_by) == ("confirmed", "normalization_name")
    assert check_one(checker, "Methylparaben", match=uncertain).status == "possible"


def test_unconditional_prohibition_is_confirmed_and_conditional_one_is_not(
    checker: RuleChecker,
) -> None:
    plain = check_one(checker, "구아네티딘")
    assert (plain.status, plain.violations[0].conditional) == ("confirmed", False)

    peroxide = RuleChecker(
        [rule("a1-all-0451", "과산화물가가 10mmol/L을 초과하는 Cedrus atlantica의 오일", 1, 451)]
    )
    result = check_one(peroxide, "과산화물가가 10mmol/L을 초과하는 Cedrus atlantica의 오일")
    assert result.status == "conditional"
    assert "과산화물가" in (result.violations[0].condition_text or "")


def test_conditional_prohibition_does_not_hide_a_restricted_confirmed_hit() -> None:
    both = RuleChecker(
        [
            rule(
                "a1-1",
                "레조시놀",
                1,
                1,
                footnote_marks=["1"],
                footnote_texts=["염모제 기준 적합 시 제외"],
            ),
            rule("a2-1", "레조시놀", 2, 1, limit_raw="0.5%", limit_percent=0.5),
        ]
    )

    assert check_one(both, "레조시놀").status == "confirmed"


def test_summary_counts_conditional_and_out_of_scope_separately(checker: RuleChecker) -> None:
    report = checker.check(
        [TokenInput(raw="p-아미노페놀"), TokenInput(raw="황색5호"), TokenInput(raw="정제수")]
    )

    assert [t.status for t in report.tokens] == ["conditional", "out_of_scope", "no_hit"]
    summary = report.summary()
    assert "조건부 금지(조건은 전성분표로 판단 불가) 1개" in summary
    assert "별표 1·2 검사 범위 밖(색소) 1개" in summary
    assert "안전하다는 뜻은 아니다" in summary


def test_color_additive_found_in_annex_is_not_out_of_scope() -> None:
    checker = RuleChecker([rule("a2-1", "황색4호", 2, 1, limit_raw="1%", limit_percent=1.0)])

    assert check_one(checker, "황색4호").status == "confirmed"


def test_master_synonym_links_a_different_spelling_but_only_as_possible() -> None:
    rules = [rule("a2-기타-0003", "과산화수소", 2, 3, limit_raw="3%", limit_percent=3.0)]
    checker = RuleChecker(rules, master_synonyms={"m-hp": ["과산화수소", "Hydrogen Peroxide"]})
    match = MatchResult(raw="하이드로젠퍼옥사이드", ingredient_id="m-hp", stage="exact", score=1.0)

    result = check_one(checker, "하이드로젠퍼옥사이드", match=match)

    assert result.status == "possible"
    assert result.violations[0].matched_by == "master_synonym"
    assert "확인이 필요" in (result.violations[0].uncertainty or "")
