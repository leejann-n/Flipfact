import pytest

from flipfact.eval import normalize as ev
from flipfact.eval.normalize_gold import GoldLabel
from flipfact.normalize.models import MatchResult
from flipfact.normalize.parser import IngredientToken


def label(kind: str, ids: tuple[str, ...] = ("ing_a",), checked: str = "") -> GoldLabel:
    return GoldLabel(
        split="dev",
        product_id="ko-001",
        token_index=0,
        token_sha8="x",
        kind=kind,
        ingredient_ids=ids,
        source="auto_exact",
        tier="A",
        needs_review=False,
        checked=checked,
    )


def result(ingredient_id: str | None, stage: str = "exact", uncertain: bool = False) -> MatchResult:
    return MatchResult(
        raw="x", ingredient_id=ingredient_id, stage=stage, score=1.0, is_uncertain=uncertain
    )


@pytest.mark.parametrize(
    "lab, res, expected",
    [
        (label("ingredient"), result("ing_a"), True),
        (label("ingredient"), result("ing_b"), False),
        (label("ingredient"), result(None, "none"), False),
        (
            label("ingredient", ("ing_a", "ing_b")),
            result("ing_b"),
            True,
        ),  # 정답 id가 여럿이면 하나만 맞아도 된다
        (label("not_in_master", ()), result(None, "none"), True),
        (label("not_in_master", ()), result("ing_a"), False),  # 없는 걸 있다고 하면 오답
        (label("not_an_ingredient", ()), result(None, "none"), True),
        (label("parse_error", ()), result("ing_a"), None),  # 분모에서 제외
        (label("ambiguous", ()), result(None, "none"), None),
    ],
)
def test_is_correct(lab, res, expected) -> None:
    assert ev.is_correct(lab, res) is expected


def row(kind: str, ids, pred, stage="exact", uncertain=False, lang="ko", checked="") -> ev.EvalRow:
    token = IngredientToken(index=0, raw="x", text="x")
    item = ev.EvalItem(label(kind, ids, checked), token, lang, "브랜드")
    res = result(pred, stage, uncertain)
    return ev.EvalRow(item, res, ev.is_correct(item.label, res))


def test_summary_excludes_parse_errors_and_counts_uncertain_and_unmatched() -> None:
    rows = [
        row("ingredient", ("ing_a",), "ing_a"),
        row("ingredient", ("ing_a",), "ing_b", uncertain=True),
        row("ingredient", ("ing_a",), None, stage="none"),
        row("parse_error", (), "ing_a"),
    ]
    s = ev.summarize(rows)
    assert (s["n"], s["correct"], s["excluded"], s["uncertain"], s["unmatched"]) == (3, 1, 1, 1, 1)
    assert s["accuracy"] == pytest.approx(1 / 3)


def test_summary_of_nothing_has_no_accuracy_instead_of_dividing_by_zero() -> None:
    assert ev.summarize([row("parse_error", (), None, stage="none")])["accuracy"] is None


def test_stage_contribution_counts_decisions_per_stage() -> None:
    rows = [
        row("ingredient", ("ing_a",), "ing_a"),
        row("ingredient", ("ing_a",), "ing_b"),
        row("ingredient", ("ing_a",), None, stage="none"),
    ]
    assert ev.stage_contribution(rows) == {
        "exact": {"decided": 2, "correct": 1},
        "none": {"decided": 1, "correct": 0},
    }


def test_group_summary_splits_by_key() -> None:
    rows = [
        row("ingredient", ("ing_a",), "ing_a", lang="ko"),
        row("ingredient", ("ing_a",), "ing_b", lang="en"),
    ]
    groups = ev.group_summary(rows, lambda r: r.item.language)
    assert groups["ko"]["accuracy"] == 1.0 and groups["en"]["accuracy"] == 0.0


def test_unknown_stage_is_an_error_not_silently_skipped() -> None:
    with pytest.raises(SystemExit, match="구현되지 않은"):
        ev.build_matchers(["embedding"], master=None)  # type: ignore[arg-type]


def test_test_split_requires_confirmation_and_refuses_a_second_run(tmp_path) -> None:
    path = tmp_path / "test_runs.csv"
    with pytest.raises(SystemExit, match="confirm-test"):
        ev.guard_test_run(path, confirm=False, allow_rerun=False, suite="real")
    ev.guard_test_run(path, confirm=True, allow_rerun=False, suite="real")  # 첫 실행은 통과
    ev.record_test_run(path, "real", ["exact"])
    with pytest.raises(SystemExit, match="이미 실행한 기록"):
        ev.guard_test_run(path, confirm=True, allow_rerun=False, suite="real")
    ev.guard_test_run(
        path, confirm=True, allow_rerun=False, suite="stress"
    )  # 다른 묶음은 따로 센다
    ev.guard_test_run(path, confirm=True, allow_rerun=True, suite="real")  # 명시하면 허용
