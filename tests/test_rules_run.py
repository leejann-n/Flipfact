"""규정 검사 평가 러너(A6) 테스트. 합성 입력만 쓰고 실제 평가셋은 읽지 않는다."""

import csv
from pathlib import Path

import pytest

from flipfact.eval.normalize_gold import token_sha8
from flipfact.eval.rules_cases import AnnexCase
from flipfact.eval.rules_run import (
    LabelRow,
    Rate,
    evaluate_annex,
    evaluate_products,
    format_report,
    read_labels,
)
from flipfact.normalize.parser import parse_ingredients
from flipfact.regulation.checker import RuleChecker
from flipfact.regulation.index import RuleRecord


def rule(rid, name, annex, **kw):  # type: ignore[no-untyped-def]
    return RuleRecord(
        id=rid,
        source_id=rid,
        law_name="규정",
        notice_no="n",
        effective_date="2026-03-18",
        annex=annex,
        category="",
        seq=1,
        name=name,
        **kw,
    )


RULES = [
    rule("a2-1", "페녹시에탄올", 2, limit_raw="1%", cas=["122-99-6"]),
    rule("a1-1", "메탄올", 1),
    rule("a1-2", "과산화물가가 10mmol/L을 초과하는 리모넨", 1),
]


def case(rid, name, annex, cas=()):  # type: ignore[no-untyped-def]
    return AnnexCase(
        case_id=f"{rid}-annex",
        split="dev",
        rule_id=rid,
        annex=annex,
        category="",
        name=name,
        cas=list(cas),
    )


def test_annex_recall_counts_name_and_cas_routes_separately() -> None:
    cases = [case("a2-1", "페녹시에탄올", 2, ["122-99-6"]), case("a1-1", "메탄올", 1)]

    result = evaluate_annex(cases, RuleChecker(RULES))

    assert result["annex2:name"] == Rate(hits=1, total=1)
    assert result["annex2:cas"] == Rate(hits=1, total=1)
    assert result["annex1:name"] == Rate(hits=1, total=1)
    assert "annex1:cas" not in result  # CAS가 없는 항목은 CAS 경로에서 빠진다


def test_rate_text_handles_zero_and_interval() -> None:
    assert "해당 없음" in Rate(hits=0, total=0).text()
    assert "1/2 = 50.0%" in Rate(hits=1, total=2).text()


def label(tokens, index, kind, expected="", group=""):  # type: ignore[no-untyped-def]
    token = tokens["p1"][index]
    return LabelRow(
        product_id="p1",
        token_index=token.index,
        token_sha8=token_sha8(token),
        label=kind,
        expected_type=expected,
        group_key=group,
    )


def test_product_report_separates_positive_na_ambiguous_and_unverified() -> None:
    tokens = {"p1": parse_ingredients("정제수, 페녹시에탄올, 메탄올, 황색5호, 리모넨, 글리세린")}
    checker = RuleChecker(RULES)
    labels = [
        label(tokens, 0, "no_candidate"),
        label(tokens, 1, "positive", "restricted", "페녹시에탄올"),
        label(tokens, 2, "positive", "restricted", "메탄올"),  # 유형이 다르다(별표 1 금지)
        label(tokens, 3, "not_applicable"),
        label(tokens, 4, "ambiguous"),
        label(tokens, 5, "no_candidate"),
    ]

    report = evaluate_products(labels, tokens, {}, checker)

    assert report.strict_recall == Rate(hits=2, total=2)
    assert report.type_correct == Rate(hits=1, total=2)  # 메탄올은 prohibited라 restricted와 다름
    assert report.false_alarm_not_applicable == Rate(hits=0, total=1)  # 색소는 범위 밖(잡지 않음)
    assert report.ambiguous_excluded == 1
    assert (report.unverified_flags, report.no_candidate_total) == (0, 2)
    assert report.missed_groups == []


def test_missed_positive_is_reported_by_group() -> None:
    tokens = {"p1": parse_ingredients("모르는성분")}

    report = evaluate_products(
        [label(tokens, 0, "positive", "restricted", "그룹A")], tokens, {}, RuleChecker(RULES)
    )

    assert report.strict_recall == Rate(hits=0, total=1)
    assert report.missed_groups == ["그룹A"]


def test_changed_token_is_an_error_not_a_silent_mismatch() -> None:
    tokens = {"p1": parse_ingredients("페녹시에탄올")}
    bad = label(tokens, 0, "positive", "restricted").model_copy(update={"token_sha8": "00000000"})

    with pytest.raises(ValueError, match="토큰이 라벨과 다르다"):
        evaluate_products([bad], tokens, {}, RuleChecker(RULES))


def test_read_labels_filters_split_and_report_mentions_limits(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(
            [
                "split",
                "product_id",
                "token_index",
                "token_sha8",
                "label",
                "expected_type",
                "checked",
                "group_key",
                "annex_rule_ids",
                "note",
            ]
        )
        w.writerow(["dev", "p1", "0", "aaaaaaaa", "positive", "restricted", "x", "g", "", ""])
        w.writerow(["test", "p2", "0", "bbbbbbbb", "positive", "restricted", "x", "g", "", ""])

    assert [r.product_id for r in read_labels(path, "dev")] == ["p1"]

    tokens = {"p1": parse_ingredients("모르는성분")}
    report = evaluate_products([label(tokens, 0, "no_candidate")], tokens, {}, RuleChecker(RULES))
    text = format_report("dev", {"annex1:name": Rate(hits=1, total=1)}, {"flag": report})
    assert "독립 검증 아님" in text and "이름 비교 라벨" in text
    assert "불확실 매칭 정책=flag" in text


def test_test_split_refuses_without_confirmation_before_reading_anything() -> None:
    from flipfact.eval.rules_run import main

    with pytest.raises(SystemExit, match="confirm-test"):
        main(["--split", "test"])


def test_dirty_worktree_blocks_test_run(monkeypatch: pytest.MonkeyPatch) -> None:
    import flipfact.eval.normalize as normalize

    monkeypatch.setattr(normalize, "worktree_is_clean", lambda: False)
    with pytest.raises(SystemExit, match="깨끗하지 않다"):
        normalize.require_clean_worktree()
    monkeypatch.setattr(normalize, "worktree_is_clean", lambda: True)
    normalize.require_clean_worktree()  # 깨끗하면 통과
