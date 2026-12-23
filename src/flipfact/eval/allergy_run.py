# ruff: noqa: E501  (한국어 설명 줄 길이)
"""알레르기 평가 러너 (ADR-044).

    uv run python -m flipfact.eval.allergy_run --split dev --predictor baseline

- 사례마다 예측기가 `found`(확정으로 찾음) / `uncertain`(비슷한 이름이 있어 확인 안내) / `none`을 돌려준다.
- 미탐률 = 양성 중 `found`가 아닌 비율(불확실 안내로만 잡힌 것도 놓친 것으로 세고 따로 센다),
  오탐률 = 음성 중 `found`인 비율. Wilson 95% 구간과 허용 건수(5%)를 함께 낸다.
- 유형별(오타·띄어쓰기·구명칭·영문 별칭·마스터 표기)·출처별(script / handwritten)·이웃 성분 음성을 나눠 보고한다.
- test는 `--confirm-test` 없이는 실행하지 않는다(보고용 1회, A6).
"""

import argparse
import hashlib
import json
import math
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from flipfact import config
from flipfact.eval.allergy_cases import AllergyCase, read_cases
from flipfact.eval.metrics import wilson_interval
from flipfact.eval.normalize import configure_utf8_output, current_commit
from flipfact.normalize.parser import parse_ingredients
from flipfact.personalize.allergy import allergy_on_label

Verdict = Literal["found", "uncertain", "none"]
Predictor = Callable[[AllergyCase], Verdict]
TARGET_RATE = 0.05  # ADR-044 결정 3: test 미탐률·오탐률 ≤ 5%


def baseline_predictor(case: AllergyCase) -> Verdict:
    """현재 운영 방식(글자 비교, `allergy_on_label`)을 그대로 쓴다. 정규화기를 쓰지 않는다."""
    texts = [t.text for t in parse_ingredients(case.ingredient_text)]
    return "found" if allergy_on_label(case.input, texts) else "none"


PREDICTORS: dict[str, Predictor] = {"baseline": baseline_predictor}


@dataclass
class AllergyScore:
    n_pos: int
    n_neg: int
    misses: int
    false_alarms: int
    uncertain_pos: int
    uncertain_neg: int
    miss_rate: float
    false_alarm_rate: float
    miss_ci: tuple[float, float]
    false_alarm_ci: tuple[float, float]
    allowed_misses: int  # 목표(5%) 안에 드는 최대 건수
    allowed_false_alarms: int
    by_type: dict[str, dict[str, int]] = field(
        default_factory=dict
    )  # pos, missed, neg, false_alarm
    by_source: dict[str, dict[str, int]] = field(default_factory=dict)
    same_notation_pos: int = 0  # 입력과 성분표 표기가 글자 비교로 같은 양성(글자 비교도 찾는다)
    neighbor_negatives: int = 0
    neighbor_false_alarms: int = 0
    outcomes: list[dict[str, object]] = field(default_factory=list)


def _row(counter: Counter) -> dict[str, int]:
    return {k: counter[k] for k in ("pos", "missed", "neg", "false_alarm")}


def score(cases: list[AllergyCase], predictor: Predictor) -> AllergyScore:
    outcomes: list[dict[str, object]] = []
    by_type: dict[str, Counter] = {}
    by_source: dict[str, Counter] = {}
    misses = false_alarms = uncertain_pos = uncertain_neg = 0
    neighbor_negatives = neighbor_false_alarms = 0
    n_pos = sum(c.expected_present for c in cases)
    n_neg = len(cases) - n_pos
    for case in cases:
        verdict = predictor(case)
        wrong = (verdict != "found") if case.expected_present else (verdict == "found")
        if case.expected_present:
            misses += wrong
            uncertain_pos += verdict == "uncertain"
        else:
            false_alarms += wrong
            uncertain_neg += verdict == "uncertain"
            if case.neighbor_id:
                neighbor_negatives += 1
                neighbor_false_alarms += wrong
        for table, key in ((by_type, case.variant_type), (by_source, case.variant_source)):
            counter = table.setdefault(key, Counter())
            counter["pos" if case.expected_present else "neg"] += 1
            counter["missed" if case.expected_present else "false_alarm"] += wrong
        outcomes.append(
            {
                "id": case.id,
                "input": case.input,
                "variant_type": case.variant_type,
                "variant_source": case.variant_source,
                "expected_present": case.expected_present,
                "verdict": verdict,
                "wrong": bool(wrong),
                "neighbor_id": case.neighbor_id,
            }
        )
    return AllergyScore(
        n_pos=n_pos,
        n_neg=n_neg,
        misses=misses,
        false_alarms=false_alarms,
        uncertain_pos=uncertain_pos,
        uncertain_neg=uncertain_neg,
        miss_rate=misses / n_pos if n_pos else 0.0,
        false_alarm_rate=false_alarms / n_neg if n_neg else 0.0,
        miss_ci=wilson_interval(misses, n_pos) if n_pos else (0.0, 0.0),
        false_alarm_ci=wilson_interval(false_alarms, n_neg) if n_neg else (0.0, 0.0),
        allowed_misses=math.floor(TARGET_RATE * n_pos),
        allowed_false_alarms=math.floor(TARGET_RATE * n_neg),
        by_type={k: _row(v) for k, v in by_type.items()},
        by_source={k: _row(v) for k, v in by_source.items()},
        same_notation_pos=sum(
            1
            for c in cases
            if c.expected_present
            and allergy_on_label(c.input, [t.text for t in parse_ingredients(c.ingredient_text)])
        ),
        neighbor_negatives=neighbor_negatives,
        neighbor_false_alarms=neighbor_false_alarms,
        outcomes=outcomes,
    )


def case_path(split: str) -> Path:
    return Path(f"data/eval/{split}/allergy_cases.jsonl")


def load_cases(split: str) -> list[AllergyCase]:
    return read_cases(case_path(split))


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _row_text(name: str, v: dict[str, int]) -> str:
    return f"    {name}: 미탐 {v['missed']}/{v['pos']}, 오탐 {v['false_alarm']}/{v['neg']}"


def format_report(split: str, name: str, result: AllergyScore) -> str:
    lines = [
        f"[allergy] split={split} predictor={name}",
        f"  미탐 {result.misses}/{result.n_pos} = {_pct(result.miss_rate)} "
        f"(Wilson 95% {_pct(result.miss_ci[0])}~{_pct(result.miss_ci[1])}, 목표 ≤5% = 허용 {result.allowed_misses}건)",
        f"  오탐 {result.false_alarms}/{result.n_neg} = {_pct(result.false_alarm_rate)} "
        f"(Wilson 95% {_pct(result.false_alarm_ci[0])}~{_pct(result.false_alarm_ci[1])}, 허용 {result.allowed_false_alarms}건)",
        f"  불확실 안내: 양성 {result.uncertain_pos}건, 음성 {result.uncertain_neg}건 (미탐·오탐에 넣지 않음)",
        f"  이웃 성분이 든 음성의 오탐: {result.neighbor_false_alarms}/{result.neighbor_negatives}",
        f"  표기가 글자 비교로 같은 양성(글자 비교도 찾는 것): {result.same_notation_pos}/{result.n_pos}",
        "  유형별 (미탐 = 놓친 양성/양성, 오탐 = 틀린 음성/음성):",
    ]
    lines += [_row_text(k, v) for k, v in sorted(result.by_type.items())]
    lines.append("  출처별:")
    lines += [_row_text(k, v) for k, v in sorted(result.by_source.items())]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    configure_utf8_output()
    parser = argparse.ArgumentParser(description="알레르기 평가 (ADR-044)")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--predictor", choices=sorted(PREDICTORS), default="baseline")
    parser.add_argument("--confirm-test", action="store_true", help="test는 보고용 1회만(A6)")
    parser.add_argument("--out", default=str(config.EVAL_RESULTS_DIR / "allergy"))
    args = parser.parse_args(argv)
    if args.split == "test" and not args.confirm_test:
        raise SystemExit(
            "test는 --confirm-test가 있어야 한다. 튜닝에는 쓰지 않는다(ADR-044 결정 9)."
        )
    cases = load_cases(args.split)
    result = score(cases, PREDICTORS[args.predictor])
    print(format_report(args.split, args.predictor, result))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = Path(args.out) / args.split / f"{stamp}-{args.predictor}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "split": args.split,
        "predictor": args.predictor,
        "commit": current_commit(),
        "cases_sha256": hashlib.sha256(
            "".join(c.model_dump_json() for c in cases).encode("utf-8")
        ).hexdigest(),
        **asdict(result),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"결과: {path}")


if __name__ == "__main__":
    main()
