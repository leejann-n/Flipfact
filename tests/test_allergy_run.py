"""알레르기 평가 러너(기준선 포함) 테스트 (ADR-044)."""

import json
from pathlib import Path

import pytest

from flipfact.eval import allergy_run
from flipfact.eval.allergy_cases import AllergyCase, CaseToken
from flipfact.eval.allergy_run import baseline_predictor, score
from flipfact.personalize.allergy import allergy_on_label


def case(
    cid: str,
    *,
    present: bool,
    vtype: str = "typo",
    source: str = "script",
    neighbor: str | None = None,
) -> AllergyCase:
    return AllergyCase(
        id=cid,
        split="dev",
        input="x",
        input_id="a",
        variant_type=vtype,  # type: ignore[arg-type]
        variant_source=source,  # type: ignore[arg-type]
        expected_present=present,
        tokens=[CaseToken(text="Water", ingredient_id="w")],
        neighbor_id=neighbor,
    )


CASES = [
    case("p1", present=True, vtype="typo"),
    case("p2", present=True, vtype="old_name", source="handwritten"),
    case("p3", present=True, vtype="spacing"),
    case("p4", present=True, vtype="spacing"),
    case("n1", present=False, vtype="master_literal"),
    case("n2", present=False, vtype="typo", neighbor="b"),
]


def test_allergy_on_label_ignores_case_space_and_symbols_but_not_names() -> None:
    assert allergy_on_label("Phenoxy Ethanol", ["Water", "phenoxyethanol"])
    assert allergy_on_label("소듐 라우릴-설페이트", ["소듐라우릴설페이트"])
    assert not allergy_on_label("페녹시에탄올", ["Phenoxyethanol"])  # 별칭·영문명은 못 찾는다
    assert not allergy_on_label("", ["Water"])


def test_perfect_predictor_has_zero_misses_and_false_alarms() -> None:
    result = score(CASES, lambda c: "found" if c.expected_present else "none")
    assert (result.n_pos, result.n_neg) == (4, 2)
    assert result.misses == 0 and result.false_alarms == 0
    assert result.miss_rate == 0.0 and result.false_alarm_rate == 0.0


def test_always_none_misses_every_positive_and_confidence_intervals_are_wilson() -> None:
    result = score(CASES, lambda c: "none")
    assert result.misses == 4 and result.false_alarms == 0
    assert result.miss_rate == 1.0
    low, high = result.miss_ci
    assert 0.5 < low < 1.0 and high == pytest.approx(1.0)  # n=4에서 구간은 넓다


def test_uncertain_is_reported_apart_and_not_counted_as_found() -> None:
    result = score(CASES, lambda c: "uncertain")
    assert result.misses == 4  # 불확실은 확정이 아니므로 양성에서는 놓친 것
    assert result.false_alarms == 0  # 음성에서는 오탐이 아니다
    assert (result.uncertain_pos, result.uncertain_neg) == (4, 2)


def test_breakdown_by_type_source_and_neighbor() -> None:
    result = score(CASES, lambda c: "none" if c.variant_type == "spacing" else "found")
    assert result.by_type["spacing"] == {"pos": 2, "missed": 2, "neg": 0, "false_alarm": 0}
    # typo: 양성 p1은 찾았고, 음성 n2는 found라서 오탐
    assert result.by_type["typo"] == {"pos": 1, "missed": 0, "neg": 1, "false_alarm": 1}
    assert result.by_source["handwritten"] == {"pos": 1, "missed": 0, "neg": 0, "false_alarm": 0}
    assert result.neighbor_false_alarms == 1 and result.neighbor_negatives == 1


def test_same_notation_positives_are_counted_apart_from_the_predictor() -> None:
    same = case("s", present=True).model_copy(
        update={"input": "water"}
    )  # 성분표의 Water와 키가 같다
    result = score([same, *CASES], lambda c: "none")
    assert result.same_notation_pos == 1


def test_baseline_predictor_uses_the_production_comparison() -> None:
    c = AllergyCase(
        id="c",
        split="dev",
        input="PHENOXY-ETHANOL",
        input_id="a",
        variant_type="spacing",
        variant_source="script",
        expected_present=True,
        tokens=[
            CaseToken(text="Phenoxyethanol", ingredient_id="a"),
            CaseToken(text="Water", ingredient_id="w"),
        ],
    )
    assert baseline_predictor(c) == "found"
    other = c.model_copy(update={"input": "페녹시에탄올"})
    assert baseline_predictor(other) == "none"


def test_test_split_is_refused_without_confirmation(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        allergy_run.main(["--split", "test", "--predictor", "baseline", "--out", str(tmp_path)])


def test_main_writes_a_result_file_for_dev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(allergy_run, "load_cases", lambda split: CASES)
    allergy_run.main(["--split", "dev", "--predictor", "baseline", "--out", str(tmp_path)])
    files = list((tmp_path / "dev").glob("*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data["split"] == "dev" and data["predictor"] == "baseline"
    assert data["n_pos"] == 4 and "miss_rate" in data and "outcomes" in data


# ---- A4-2: 네 가지 상태 집계, 정책 격자, 선택 규칙 ----


def test_four_state_counts_and_silent_misses() -> None:
    verdicts = {
        "p1": "found",
        "p2": "none",
        "p3": "uncertain",
        "p4": "unrecognized",
        "n1": "uncertain",
        "n2": "unrecognized",
    }
    result = score(CASES, lambda c: verdicts[c.id])
    assert result.misses == 3  # 엄격 미탐: found가 아닌 양성
    assert result.silent_misses == 1  # 안내 없이 놓친 것(none)
    assert (result.uncertain_pos, result.unrecognized_pos) == (1, 1)
    assert (result.uncertain_neg, result.unrecognized_neg) == (1, 1)
    assert result.false_alarms == 0
    assert result.neg_warnings == 2  # 음성의 불필요한 경고


def test_prediction_detail_is_kept_in_the_outcomes() -> None:
    from flipfact.eval.allergy_run import Prediction

    result = score(
        CASES[:1],
        lambda c: Prediction(
            "found", token_text="페녹시에탄올", via="id", note="입력→페녹시에탄올"
        ),
    )
    outcome = result.outcomes[0]
    assert (
        outcome["token_text"] == "페녹시에탄올"
        and outcome["via"] == "id"
        and outcome["note"] == "입력→페녹시에탄올"
    )


def test_grid_has_eight_settings_with_the_default_first() -> None:
    from flipfact.eval.allergy_run import policy_grid

    grid = policy_grid()
    assert len(grid) == 8 and len({g.name for g in grid}) == 8
    assert (
        grid[0].policy.input_uncertain == "candidates"
        and grid[0].policy.use_alternatives
        and grid[0].use_cas
    )


def row(
    name: str, *, miss: int, silent: int, fa: int, warn: int, deviations: int, allowed_fa: int = 6
):
    from flipfact.eval.allergy_run import GridRow

    return GridRow(
        name=name,
        strict_misses=miss,
        silent_misses=silent,
        false_alarms=fa,
        allowed_false_alarms=allowed_fa,
        neg_warnings=warn,
        deviations=deviations,
    )


def test_selection_rule_follows_the_adr_order() -> None:
    from flipfact.eval.allergy_run import select_config

    # ① 오탐이 허용 건수를 넘는 설정은 후보가 아니다 (엄격 미탐이 가장 적어도)
    assert (
        select_config(
            [
                row("a", miss=1, silent=0, fa=7, warn=0, deviations=0),
                row("b", miss=5, silent=0, fa=0, warn=0, deviations=0),
            ]
        ).name
        == "b"
    )
    # ② 엄격 미탐이 적은 쪽
    assert (
        select_config(
            [
                row("a", miss=4, silent=0, fa=0, warn=0, deviations=0),
                row("b", miss=3, silent=9, fa=3, warn=9, deviations=3),
            ]
        ).name
        == "b"
    )
    # ③ 같으면 조용한 미탐이 적은 쪽
    assert (
        select_config(
            [
                row("a", miss=3, silent=2, fa=0, warn=0, deviations=0),
                row("b", miss=3, silent=1, fa=5, warn=9, deviations=3),
            ]
        ).name
        == "b"
    )
    # ④ 같으면 불필요한 경고가 적은 쪽
    assert (
        select_config(
            [
                row("a", miss=3, silent=1, fa=0, warn=5, deviations=0),
                row("b", miss=3, silent=1, fa=0, warn=4, deviations=3),
            ]
        ).name
        == "b"
    )
    # ⑤ 같으면 기본값과 다른 정책이 적은 쪽, 그다음 오탐이 적은 쪽, 그다음 격자 순서
    assert (
        select_config(
            [
                row("a", miss=3, silent=1, fa=0, warn=4, deviations=2),
                row("b", miss=3, silent=1, fa=0, warn=4, deviations=1),
            ]
        ).name
        == "b"
    )
    assert (
        select_config(
            [
                row("a", miss=3, silent=1, fa=2, warn=4, deviations=1),
                row("b", miss=3, silent=1, fa=1, warn=4, deviations=1),
            ]
        ).name
        == "b"
    )
    assert (
        select_config(
            [
                row("a", miss=3, silent=1, fa=1, warn=4, deviations=1),
                row("b", miss=3, silent=1, fa=1, warn=4, deviations=1),
            ]
        ).name
        == "a"
    )


def test_selection_fails_loudly_when_no_setting_meets_the_false_alarm_limit() -> None:
    from flipfact.eval.allergy_run import select_config

    with pytest.raises(ValueError):
        select_config([row("a", miss=1, silent=0, fa=7, warn=0, deviations=0)])


def test_normalizer_predictor_normalizes_each_text_once_and_uses_the_policy() -> None:
    from flipfact.eval.allergy_run import NormalizerPredictor
    from flipfact.normalize.models import MatchResult
    from flipfact.personalize.allergy import AllergyPolicy

    class Counting:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
            self.calls.append(raw)
            ids = {"Phenoxyethanol": "pe", "페녹시에탄올": "pe", "Water": "w"}
            return MatchResult(
                raw=raw,
                ingredient_id=ids.get(raw),
                stage="exact" if raw in ids else "none",
                score=1.0,
            )

    counting = Counting()
    case = AllergyCase(
        id="c",
        split="dev",
        input="Phenoxyethanol",
        input_id="pe",
        variant_type="master_literal",
        variant_source="script",
        expected_present=True,
        tokens=[
            CaseToken(text="페녹시에탄올", ingredient_id="pe"),
            CaseToken(text="Water", ingredient_id="w"),
        ],
    )
    predictor = NormalizerPredictor(counting, AllergyPolicy(), same=lambda a, b: a == b)
    first = predictor(case)
    assert first.verdict == "found" and first.via == "id" and first.token_text == "페녹시에탄올"
    n = len(counting.calls)
    predictor(case)
    assert len(counting.calls) == n  # 같은 성분표·같은 입력은 다시 정규화하지 않는다


def test_grid_is_refused_for_the_test_split(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        allergy_run.main(["--split", "test", "--confirm-test", "--grid", "--out", str(tmp_path)])


def test_the_twelve_baseline_found_dev_cases_stay_found_whatever_the_normalizer_says() -> None:
    """ADR-044 결정 15: 글자가 같으면 무조건 found. 정규화기가 못 찾아도 12건은 그대로다."""
    from flipfact.eval.allergy_run import NormalizerPredictor, baseline_predictor, load_cases
    from flipfact.normalize.models import MatchResult
    from flipfact.personalize.allergy import AllergyPolicy

    class Blind:
        def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
            return MatchResult(raw=raw, ingredient_id=None, stage="none", score=0.0)

    cases = load_cases("dev")
    found_before = [c for c in cases if c.expected_present and baseline_predictor(c) == "found"]
    assert len(found_before) == 12
    predictor = NormalizerPredictor(Blind(), AllergyPolicy(), same=lambda a, b: a == b)
    assert all(predictor(c).verdict == "found" for c in found_before)


# ---- A4-4: 사람이 판정한 "같은 성분" 쌍 (지표에 합산하지 않는다) ----


def test_human_same_pairs_are_read_and_only_the_same_decisions_are_kept(tmp_path: Path) -> None:
    from flipfact.eval.allergy_run import read_human_same_pairs

    path = tmp_path / "d.csv"
    path.write_text(
        "group,label,ingredient_ids,decision,decided_by,date,basis\n"
        "1,x,a|b,same,human,2026-12-23,근거\n"
        "2,y,c|d|e,exclude,human,2026-12-23,근거\n",
        encoding="utf-8",
    )
    assert read_human_same_pairs(path) == [frozenset({"a", "b"})]


def test_human_pairs_are_none_by_ids_and_found_only_with_the_equivalence() -> None:
    from flipfact.eval.allergy_run import check_human_pairs
    from flipfact.normalize.models import MatchResult

    names = {"a": "캐모마일꽃오일", "b": "마트리카리아꽃오일"}

    class Exact:
        def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
            ids = {v: k for k, v in names.items()}
            return MatchResult(raw=raw, ingredient_id=ids.get(raw), stage="exact", score=1.0)

    pair = frozenset({"a", "b"})
    rows = check_human_pairs(Exact(), names.get, [pair])  # type: ignore[arg-type]
    assert len(rows) == 2  # 두 방향
    assert {r.without_equivalence for r in rows} == {"none"}
    assert {r.with_equivalence for r in rows} == {"found"}
