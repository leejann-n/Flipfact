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
import csv
import hashlib
import json
import math
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from flipfact import config
from flipfact.eval.allergy_cases import DECISIONS_PATH, AllergyCase, read_cases
from flipfact.eval.metrics import wilson_interval
from flipfact.eval.normalize import configure_utf8_output, current_commit
from flipfact.normalize.models import MatchResult
from flipfact.normalize.parser import parse_ingredients
from flipfact.personalize.allergy import (
    AllergyPolicy,
    SameIngredient,
    allergy_on_label,
    check_allergy,
)

Verdict = Literal["found", "uncertain", "unrecognized", "none"]


@dataclass(frozen=True)
class Prediction:
    """예측기가 돌려주는 판정과 진단 정보. 문자열만 돌려줘도 된다."""

    verdict: Verdict
    token_text: str | None = None
    via: str | None = None
    note: str = ""


class Matcher(Protocol):
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult: ...


Predictor = Callable[[AllergyCase], "Verdict | Prediction"]
TARGET_RATE = 0.05  # ADR-044 결정 3: test 미탐률·오탐률 ≤ 5%


def baseline_predictor(case: AllergyCase) -> Verdict:
    """현재 운영 방식(글자 비교, `allergy_on_label`)을 그대로 쓴다. 정규화기를 쓰지 않는다."""
    texts = [t.text for t in parse_ingredients(case.ingredient_text)]
    return "found" if allergy_on_label(case.input, texts) else "none"


class _Tok:
    """성분표 토큰: 글자와 정규화 결과."""

    def __init__(self, text: str, match: MatchResult) -> None:
        self.text = text
        self.match = match


class _CachedMatcher:
    """같은 글자는 다시 정규화하지 않는다(8개 설정이 같은 입력·성분표를 반복해서 본다)."""

    def __init__(self, matcher: Matcher) -> None:
        self._matcher = matcher
        self._cache: dict[tuple[str, tuple[str, ...]], MatchResult] = {}

    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        key = (raw, alternatives)
        if key not in self._cache:
            self._cache[key] = self._matcher.match(raw, alternatives)
        return self._cache[key]


class NormalizerPredictor:
    """정규화기로 입력을 마스터 성분에 연결해 판정한다(ADR-044 결정 15). 정규화기는 바꾸지 않는다."""

    def __init__(
        self,
        matcher: Matcher,
        policy: AllergyPolicy,
        same: Callable[[str, str], bool],
    ) -> None:
        self._matcher = matcher if isinstance(matcher, _CachedMatcher) else _CachedMatcher(matcher)
        self._policy = policy
        self._same = same
        self._labels: dict[str, list[_Tok]] = {}

    def _tokens(self, text: str) -> list[_Tok]:
        if text not in self._labels:
            self._labels[text] = [
                _Tok(t.text, self._matcher.match(t.text, t.alternatives))
                for t in parse_ingredients(text)
            ]
        return self._labels[text]

    def __call__(self, case: AllergyCase) -> Prediction:
        result = check_allergy(
            case.input,
            self._tokens(case.ingredient_text),
            self._matcher,
            policy=self._policy,
            same=self._same,
        )
        m = result.input_match
        note = (
            f"입력→{m.ingredient_id} ({m.stage}, {m.score:.2f}{', 불확실' if m.is_uncertain else ''})"
            if m is not None and m.ingredient_id
            else "입력→못 찾음"
        )
        return Prediction(result.status, result.token_text, result.via, note)


PREDICTORS: dict[str, Predictor] = {"baseline": baseline_predictor}


@dataclass(frozen=True)
class GridConfig:
    name: str
    policy: AllergyPolicy
    use_cas: bool
    deviations: int  # 기본값(candidates·씀·봄)과 다른 정책의 개수


def policy_grid() -> list[GridConfig]:
    """ADR-044 결정 16의 2×2×2 격자. 기본값 설정이 맨 앞이다."""
    grid = []
    for mode in ("candidates", "unrecognized"):
        for alternatives in (True, False):
            for cas in (True, False):
                name = f"{mode}|{'alt' if alternatives else 'noalt'}|{'cas' if cas else 'nocas'}"
                deviations = (mode != "candidates") + (not alternatives) + (not cas)
                grid.append(
                    GridConfig(name, AllergyPolicy(mode, alternatives), cas, deviations)  # type: ignore[arg-type]
                )
    return grid


@dataclass(frozen=True)
class GridRow:
    name: str
    strict_misses: int
    silent_misses: int
    false_alarms: int
    allowed_false_alarms: int
    neg_warnings: int
    deviations: int


def select_config(rows: list[GridRow]) -> GridRow:
    """ADR-044 결정 16의 선택 규칙. 오탐이 허용 건수 이내인 설정만 후보이고, 후보가 없으면 오류다."""
    candidates = [(i, r) for i, r in enumerate(rows) if r.false_alarms <= r.allowed_false_alarms]
    if not candidates:
        raise ValueError("오탐 허용 건수 이내인 설정이 없다")
    return min(
        candidates,
        key=lambda ir: (
            ir[1].strict_misses,
            ir[1].silent_misses,
            ir[1].neg_warnings,
            ir[1].deviations,
            ir[1].false_alarms,
            ir[0],
        ),
    )[1]


@dataclass(frozen=True)
class HumanPairRow:
    """사람이 "같은 성분"이라고 판정한 쌍을 한 방향으로 본 결과."""

    input: str
    label_name: str
    without_equivalence: Verdict
    with_equivalence: Verdict


def read_human_same_pairs(path: Path) -> list[frozenset[str]]:
    """`allergy_human_decisions.csv`에서 `same`으로 판정된 레코드 쌍만 읽는다."""
    pairs: list[frozenset[str]] = []
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row["decision"] == "same":
                pairs.append(frozenset(row["ingredient_ids"].split("|")))
    return pairs


def check_human_pairs(
    matcher: Matcher,
    name_of: Callable[[str], str | None],
    pairs: list[frozenset[str]],
    same: Callable[[str, str], bool] | None = None,
) -> list[HumanPairRow]:
    """한쪽 이름을 입력, 다른 쪽 이름을 성분표로 놓고 양방향으로 판정한다. 지표에는 넣지 않는다."""
    base = same or SameIngredient()
    equivalent = SameIngredient(equivalences=pairs)
    cached = _CachedMatcher(matcher)
    rows: list[HumanPairRow] = []
    for pair in pairs:
        for a, b in (sorted(pair), sorted(pair, reverse=True)):
            name_a, name_b = name_of(a), name_of(b)
            if not name_a or not name_b:
                continue
            tokens = [_Tok(name_b, cached.match(name_b))]
            plain = check_allergy(name_a, tokens, cached, same=base).status
            human = check_allergy(name_a, tokens, cached, same=equivalent).status
            rows.append(HumanPairRow(name_a, name_b, plain, human))
    return rows


def build_real_normalizer() -> Matcher:
    """운영과 같은 구성(exact → fuzzy → embedding)이다. 정규화기를 따로 만들지 않는다."""
    from flipfact.clients.embedding import SentenceTransformerClient
    from flipfact.normalize.embedding import EmbeddingMatcher
    from flipfact.normalize.exact import ExactMatcher
    from flipfact.normalize.fuzzy import FuzzyMatcher
    from flipfact.normalize.master import MasterTable
    from flipfact.normalize.pipeline import NormalizationPipeline

    master = MasterTable()
    embedder = SentenceTransformerClient(config.EMBEDDING_MODEL)
    return NormalizationPipeline(
        [ExactMatcher(master), FuzzyMatcher(master), EmbeddingMatcher(master, embedder)]
    )


def run_grid(
    cases: list[AllergyCase], matcher: Matcher
) -> "tuple[list[GridRow], dict[str, AllergyScore], GridRow]":
    cached = _CachedMatcher(matcher)
    sames = {use: SameIngredient.from_db(config.DB_PATH, use_cas=use) for use in (True, False)}
    rows: list[GridRow] = []
    scores: dict[str, AllergyScore] = {}
    for cfg in policy_grid():
        result = score(cases, NormalizerPredictor(cached, cfg.policy, sames[cfg.use_cas]))
        scores[cfg.name] = result
        rows.append(
            GridRow(
                cfg.name,
                result.misses,
                result.silent_misses,
                result.false_alarms,
                result.allowed_false_alarms,
                result.neg_warnings,
                cfg.deviations,
            )
        )
    return rows, scores, select_config(rows)


def format_grid(rows: list[GridRow], chosen: GridRow, n_pos: int, n_neg: int) -> str:
    lines = [
        f"{'설정':<28}{'엄격 미탐':>12}{'조용한 미탐':>12}{'오탐':>10}{'음성의 경고':>12}",
    ]
    for r in rows:
        mark = "  ← 선택" if r.name == chosen.name else ""
        lines.append(
            f"{r.name:<28}{f'{r.strict_misses}/{n_pos}':>12}{f'{r.silent_misses}/{n_pos}':>12}"
            f"{f'{r.false_alarms}/{n_neg}':>10}{f'{r.neg_warnings}/{n_neg}':>12}{mark}"
        )
    return "\n".join(lines)


@dataclass
class AllergyScore:
    n_pos: int
    n_neg: int
    misses: int
    false_alarms: int
    uncertain_pos: int
    uncertain_neg: int
    unrecognized_pos: int
    unrecognized_neg: int
    silent_misses: int  # 양성 중 none: 안내 없이 놓침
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

    @property
    def neg_warnings(self) -> int:
        """음성에 뜬 uncertain·unrecognized 안내(불필요한 경고)."""
        return self.uncertain_neg + self.unrecognized_neg


def _row(counter: Counter) -> dict[str, int]:
    return {k: counter[k] for k in ("pos", "missed", "neg", "false_alarm")}


def score(cases: list[AllergyCase], predictor: Predictor) -> AllergyScore:
    outcomes: list[dict[str, object]] = []
    by_type: dict[str, Counter] = {}
    by_source: dict[str, Counter] = {}
    misses = false_alarms = uncertain_pos = uncertain_neg = 0
    unrecognized_pos = unrecognized_neg = silent_misses = 0
    neighbor_negatives = neighbor_false_alarms = 0
    n_pos = sum(c.expected_present for c in cases)
    n_neg = len(cases) - n_pos
    for case in cases:
        prediction = predictor(case)
        detail = prediction if isinstance(prediction, Prediction) else Prediction(prediction)
        verdict = detail.verdict
        wrong = (verdict != "found") if case.expected_present else (verdict == "found")
        if case.expected_present:
            misses += wrong
            uncertain_pos += verdict == "uncertain"
            unrecognized_pos += verdict == "unrecognized"
            silent_misses += verdict == "none"
        else:
            false_alarms += wrong
            uncertain_neg += verdict == "uncertain"
            unrecognized_neg += verdict == "unrecognized"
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
                "token_text": detail.token_text,
                "via": detail.via,
                "note": detail.note,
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
        unrecognized_pos=unrecognized_pos,
        unrecognized_neg=unrecognized_neg,
        silent_misses=silent_misses,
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
        f"  조용한 미탐(none) {result.silent_misses}건 / 안내된 미탐: uncertain {result.uncertain_pos}, unrecognized {result.unrecognized_pos}",
        f"  음성의 안내(오탐 아님): uncertain {result.uncertain_neg}, unrecognized {result.unrecognized_neg}",
        f"  이웃 성분이 든 음성의 오탐: {result.neighbor_false_alarms}/{result.neighbor_negatives}",
        f"  표기가 글자 비교로 같은 양성(글자 비교도 찾는 것): {result.same_notation_pos}/{result.n_pos}",
        "  유형별 (미탐 = 놓친 양성/양성, 오탐 = 틀린 음성/음성):",
    ]
    lines += [_row_text(k, v) for k, v in sorted(result.by_type.items())]
    lines.append("  출처별:")
    lines += [_row_text(k, v) for k, v in sorted(result.by_source.items())]
    return "\n".join(lines)


def _print_human_pairs() -> None:
    from flipfact.eval.allergy_master import AllergyMaster

    master = AllergyMaster()
    path = DECISIONS_PATH
    pairs = read_human_same_pairs(path)
    rows = check_human_pairs(
        build_real_normalizer(),
        master.name_ko,
        pairs,
        SameIngredient.from_db(config.DB_PATH),
    )
    print(
        f"사람 판정 같은 성분 {len(pairs)}쌍, {len(rows)}방향 (지표에 합산하지 않음, 비율을 말하지 않음)"
    )
    for r in rows:
        print(
            f"  입력 {r.input} / 성분표 {r.label_name}: 현재 {r.without_equivalence}, 판정 파일 적용 {r.with_equivalence}"
        )


def main(argv: list[str] | None = None) -> None:
    configure_utf8_output()
    parser = argparse.ArgumentParser(description="알레르기 평가 (ADR-044)")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--predictor", choices=("baseline", "normalizer"), default="baseline")
    parser.add_argument(
        "--grid", action="store_true", help="dev에서 정책 8개를 비교한다(ADR-044 결정 16)"
    )
    parser.add_argument("--human-pairs", action="store_true", help="사람 판정 같은 성분 쌍 확인")
    parser.add_argument("--confirm-test", action="store_true", help="test는 보고용 1회만(A6)")
    parser.add_argument("--out", default=str(config.EVAL_RESULTS_DIR / "allergy"))
    args = parser.parse_args(argv)
    if args.grid and args.split != "dev":
        raise SystemExit("정책 격자 비교는 dev에서만 한다(튜닝은 dev, ADR-044 결정 9·16).")
    if args.split == "test" and not args.confirm_test:
        raise SystemExit(
            "test는 --confirm-test가 있어야 한다. 튜닝에는 쓰지 않는다(ADR-044 결정 9)."
        )
    if args.human_pairs:
        _print_human_pairs()
        return
    cases = load_cases(args.split)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    case_hash = hashlib.sha256(
        "".join(c.model_dump_json() for c in cases).encode("utf-8")
    ).hexdigest()
    base = {"split": args.split, "commit": current_commit(), "cases_sha256": case_hash}
    out_dir = Path(args.out) / args.split
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.grid:
        rows, scores, chosen = run_grid(cases, build_real_normalizer())
        n_pos = sum(c.expected_present for c in cases)
        print(format_grid(rows, chosen, n_pos, len(cases) - n_pos))
        print(f"선택: {chosen.name}")
        path = out_dir / f"{stamp}-grid.json"
        payload = {
            **base,
            "predictor": "grid",
            "chosen": chosen.name,
            "rows": [asdict(r) for r in rows],
            "scores": {name: asdict(sc) for name, sc in scores.items()},
        }
    else:
        predictor = PREDICTORS.get(args.predictor) or NormalizerPredictor(
            build_real_normalizer(), AllergyPolicy(), SameIngredient.from_db(config.DB_PATH)
        )
        result = score(cases, predictor)
        print(format_report(args.split, args.predictor, result))
        path = out_dir / f"{stamp}-{args.predictor}.json"
        payload = {**base, "predictor": args.predictor, **asdict(result)}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"결과: {path}")


if __name__ == "__main__":
    main()
