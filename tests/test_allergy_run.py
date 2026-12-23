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
