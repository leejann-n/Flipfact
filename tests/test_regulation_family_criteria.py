"""계열 승인 기준 테스트."""

from flipfact.regulation.families import SeriesCandidate, find_series_candidates, series_alias
from flipfact.regulation.family_criteria import judge_candidate
from flipfact.regulation.index import RuleRecord


def rule(rid: str, name: str, *, annex: int = 2, limit: str | None = "0.02%", note=None, marks=()):  # type: ignore[no-untyped-def]
    return RuleRecord(
        id=rid,
        source_id=f"고시 {rid}",
        law_name="규정",
        notice_no="고시",
        effective_date="2026-03-18",
        annex=annex,
        category="기타",
        seq=1,
        name=name,
        name_lines=[name],
        limit_raw=limit,
        note_raw=note,
        footnote_marks=list(marks),
    )


def verdict_for(rules: list[RuleRecord]):  # type: ignore[no-untyped-def]
    (candidate,) = find_series_candidates(rules)
    return judge_candidate(candidate, rules)


ROSE = [rule(f"r{n}", f"로즈 케톤-{n}") for n in (3, 4, 5)]


def test_same_annex_limit_and_condition_is_approved() -> None:
    verdict = verdict_for(ROSE)

    assert verdict.decision == "approved"
    assert verdict.alias == "로즈 케톤"
    assert verdict.rule_ids == ["r3", "r4", "r5"]


def test_different_limit_is_rejected() -> None:
    rules = [
        rule("r3", "벤조페논-3", limit="2.4%"),
        rule("r4", "벤조페논-4", limit="5%"),
        rule("r8", "벤조페논-8", limit="3%"),
    ]

    verdict = verdict_for(rules)

    assert verdict.decision == "rejected"
    assert any("사용한도" in reason for reason in verdict.reasons)


def test_different_annex_condition_or_footnote_is_rejected() -> None:
    for changed in (
        rule("r5", "로즈 케톤-5", annex=1),
        rule("r5", "로즈 케톤-5", note="기타 제품에는 사용금지"),
        rule("r5", "로즈 케톤-5", marks=["1"]),
    ):
        assert verdict_for([*ROSE[:2], changed]).decision == "rejected"


def test_whitespace_only_difference_is_not_a_difference() -> None:
    rules = [ROSE[0], ROSE[1], rule("r5", "로즈 케톤-5", limit="0.02 %".replace(" ", ""))]
    rules[1] = rule("r4", "로즈 케톤-4", limit=" 0.02%\n")

    assert verdict_for(rules).decision == "approved"


def test_too_short_stem_is_undecidable() -> None:
    rules = [rule(f"c{n}", f"CI {n}000", limit=None) for n in (1, 2, 3)]

    verdict = verdict_for(rules)

    assert verdict.decision == "undecidable"
    assert "짧" in verdict.reasons[0]


def test_family_with_members_outside_the_group_is_undecidable() -> None:
    rules = [
        *[rule(f"h{n}", f"에이치시 청색 No. {n}", annex=1, limit=None) for n in (2, 11, 13)],
        rule("h4", "N-메칠 반응생성물(에이치시 청색 No. 4) 및 그 염류", annex=1, limit=None),
    ]
    candidate = SeriesCandidate(
        stem="에이치시청색no", rule_ids=["h11", "h13", "h2"], names=["에이치시 청색 No. 11"] * 3
    )

    verdict = judge_candidate(candidate, rules)

    assert verdict.decision == "undecidable"
    assert "h4" in verdict.reasons[0]


def test_rejection_takes_precedence_over_undecidable() -> None:
    rules = [rule(f"c{n}", f"CI {n}000", limit=f"{n}%") for n in (1, 2, 3)]

    assert verdict_for(rules).decision == "rejected"


def test_series_alias_keeps_original_spacing() -> None:
    assert series_alias("시스-로즈 케톤-2") == "로즈 케톤"
    assert series_alias("트랜스-로즈 케톤-5") == "로즈 케톤"
    assert series_alias("벤조페논-3") == "벤조페논"


def test_user_decision_applies_only_to_undecidable(tmp_path):  # type: ignore[no-untyped-def]
    from flipfact.regulation.family_criteria import apply_user_decision, load_user_decisions

    path = tmp_path / "d.csv"
    path.write_text(
        "stem,decision,decided_by,decided_on,reason\nci,rejected,사용자,2026-12-16,개별 색소\n"
        "로즈케톤,rejected,사용자,2026-12-16,기준이 승인한 것을 뒤집으려는 시도\n",
        encoding="utf-8",
    )
    decisions = load_user_decisions(path)
    ci = verdict_for([rule(f"c{n}", f"CI {n}000", limit=None) for n in (1, 2, 3)])
    rose = verdict_for(ROSE)

    assert apply_user_decision(ci, decisions).decision == "rejected"
    assert apply_user_decision(rose, decisions).decision == "approved"  # 기준이 정한 것은 그대로


def test_user_decision_file_requires_reason_and_valid_decision(tmp_path):  # type: ignore[no-untyped-def]
    import pytest

    from flipfact.regulation.family_criteria import load_user_decisions

    bad = tmp_path / "d.csv"
    bad.write_text(
        "stem,decision,decided_by,decided_on,reason\nci,maybe,사용자,x,이유\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="approved/rejected"):
        load_user_decisions(bad)
    bad.write_text(
        "stem,decision,decided_by,decided_on,reason\nci,rejected,사용자,x,\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="이유"):
        load_user_decisions(bad)
