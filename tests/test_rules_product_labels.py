"""rules 평가셋 (b) 라벨 생성 테스트."""

from pathlib import Path

import pytest

from flipfact.eval.regulation_xcheck import ApiRecord
from flipfact.eval.regulation_xcheck import RuleRecord as XRule
from flipfact.eval.rules_product_labels import (
    GroupDecision,
    auto_decisions,
    build_label_rows,
    load_group_decisions,
)
from flipfact.eval.rules_products import CandidateFinder
from flipfact.normalize.parser import parse_ingredients
from flipfact.regulation.index import RuleRecord


def rrule(rid, name, annex, *, limit=None, note=None, marks=()):  # type: ignore[no-untyped-def]
    return RuleRecord(
        id=rid,
        source_id=f"고시 {rid}",
        law_name="규정",
        notice_no="고시",
        effective_date="2026-03-18",
        annex=annex,
        category="",
        seq=1,
        name=name,
        limit_raw=limit,
        note_raw=note,
        footnote_marks=list(marks),
    )


RULES = [
    rrule("a2-1", "페녹시에탄올", 2, limit="1%"),
    rrule("a2-2", "레조시놀", 2, limit="2%"),
    rrule("a1-2", "레조시놀", 1, marks=["1"]),  # 같은 물질이 별표 1·2에 있다 -> 자동 승인 불가
]
XRULES = [XRule(id=r.id, annex=r.annex, category="", names=[r.name]) for r in RULES]
APIS = [
    ApiRecord(id="api1", name_ko="페녹시에탄올", names_en=["Phenoxyethanol"], korea_limited=True),
    ApiRecord(id="api2", name_ko="레조시놀", korea_limited=True),
    ApiRecord(id="api3", name_ko="토코페롤", korea_limited=True),  # 별표 항목을 이름으로 못 찾는다
]


def candidates(text: str):  # type: ignore[no-untyped-def]
    return CandidateFinder(APIS, XRULES).find("p1", parse_ingredients(text))


def test_auto_approves_only_groups_with_one_consistent_annex_signature() -> None:
    found = candidates("정제수, 페녹시에탄올, 레조시놀, 토코페롤")

    approved = auto_decisions(found, APIS, XRULES, RULES)

    assert set(approved) == {"페녹시에탄올"}
    decision = approved["페녹시에탄올"]
    assert (decision.label, decision.expected_type, decision.checked) == (
        "positive",
        "restricted",
        "name_link_auto",
    )
    assert decision.annex_rule_ids == ["a2-1"]


def test_rows_cover_every_token_and_mark_non_candidates() -> None:
    tokens = {"p1": parse_ingredients("정제수, 페녹시에탄올, 토코페롤")}
    found = CandidateFinder(APIS, XRULES).find("p1", tokens["p1"])
    decisions = {
        "페녹시에탄올": GroupDecision(
            group_key="페녹시에탄올", label="positive", expected_type="restricted", checked="x"
        ),
        "토코페롤": GroupDecision(
            group_key="토코페롤", label="ambiguous", checked="llm_assisted", note="n"
        ),
    }

    rows = build_label_rows("dev", tokens, found, decisions)

    assert [r["label"] for r in rows] == ["no_candidate", "positive", "ambiguous"]
    assert all("정제수" not in " ".join(r.values()) for r in rows)  # 원문은 라벨에 없다
    assert rows[0]["note"].startswith("후보 미검출")


def test_undecided_candidate_group_is_an_error_not_silently_skipped() -> None:
    tokens = {"p1": parse_ingredients("페녹시에탄올")}
    found = CandidateFinder(APIS, XRULES).find("p1", tokens["p1"])

    with pytest.raises(ValueError, match="결정이 없는"):
        build_label_rows("dev", tokens, found, {})


def write(path: Path, body: str) -> Path:
    path.write_text(
        "group_key,decision,expected_type,checked,annex_rule_ids,note\n" + body, encoding="utf-8"
    )
    return path


def test_decision_file_loads_and_rejects_bad_rows(tmp_path: Path) -> None:
    ok = write(tmp_path / "ok.csv", "토코페롤,positive,restricted,llm_assisted,a2-1,별표 2 #35\n")
    assert load_group_decisions(ok)["토코페롤"].checked == "llm_assisted"

    for body, message in (
        ("토코페롤,maybe,,llm_assisted,,근거\n", "decision 값"),
        ("토코페롤,positive,restricted,llm_assisted,a2-1,\n", "근거"),
        ("토코페롤,positive,,llm_assisted,a2-1,근거\n", "expected_type"),
        ("a,positive,restricted,x,,n\na,ambiguous,,x,,n\n", "중복"),
    ):
        with pytest.raises(ValueError, match=message):
            load_group_decisions(write(tmp_path / "bad.csv", body))
