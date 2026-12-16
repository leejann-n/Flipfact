import csv
import io
import json
import sys
from datetime import datetime

import pytest

from flipfact import config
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
        ev.build_matchers(["nope"], master=None)  # type: ignore[arg-type]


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


def test_test_run_record_keeps_time_commit_and_frozen_config(tmp_path, monkeypatch) -> None:
    """나중에 "어떤 설정으로 test를 봤는가"를 증명할 수 있어야 한다."""
    monkeypatch.setattr(ev, "current_commit", lambda: "abc1234")
    path = tmp_path / "test_runs.csv"
    ev.record_test_run(path, "real", ["exact", "fuzzy", "embedding"])
    with path.open(encoding="utf-8", newline="") as f:
        (row,) = list(csv.DictReader(f))
    assert row["commit"] == "abc1234"
    assert row["suite"] == "real" and row["stages"] == "exact+fuzzy+embedding"
    datetime.fromisoformat(row["time"])  # 실행 시각이 ISO 형식으로 남는다
    saved = json.loads(row["config"])
    assert saved["fuzzy_scorer"] == config.FUZZY_SCORER
    assert saved["fuzzy_threshold"] == config.FUZZY_THRESHOLD
    assert saved["embedding_model"] == config.EMBEDDING_MODEL
    assert saved["embedding_threshold"] == config.EMBEDDING_THRESHOLD
    # 불확실 표시 기준도 결과를 바꾸므로 함께 남긴다
    assert saved["fuzzy_margin"] == config.FUZZY_MARGIN
    assert saved["embedding_uncertain_band"] == config.EMBEDDING_UNCERTAIN_BAND


def test_report_output_survives_a_cp949_console(monkeypatch) -> None:
    """Windows 콘솔(cp949)에서 리포트의 `—`가 UnicodeEncodeError를 내던 문제의 재현."""
    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp949", newline="\n")
    monkeypatch.setattr(sys, "stdout", console)
    with pytest.raises(UnicodeEncodeError):  # 고치기 전 상태 확인
        print("a — b")
        console.flush()
    raw.seek(0)
    raw.truncate()
    console = io.TextIOWrapper(raw, encoding="cp949", newline="\n")
    monkeypatch.setattr(sys, "stdout", console)
    ev.configure_utf8_output()
    print("a — b")
    console.flush()
    assert raw.getvalue().decode("utf-8") == "a — b\n"


def test_utf8_setup_ignores_streams_that_cannot_be_reconfigured(monkeypatch) -> None:
    """pytest의 capture 같은 스트림에는 reconfigure가 없을 수 있다. 그래도 죽지 않는다."""
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    ev.configure_utf8_output()
