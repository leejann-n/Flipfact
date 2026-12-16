"""규정 검사 평가 러너 (Phase 03 A6). ADR-014의 평가셋 (a)(b)를 잰다.

- (a) 별표 항목 80건: 항목 이름만 넣었을 때 / CAS만 넣었을 때 그 항목이 결과에 나오는가.
  정답이 별표에서 구성상 정해진 것이라 **독립 검증이 아니다**(조회 경로의 재현율만 본다).
- (b) 제품 30개 토큰 라벨: 양성 토큰을 잡는가(엄격: confirmed·conditional / 느슨: possible 포함),
  유형이 맞는가, 해당 없음(`not_applicable`)을 잘못 잡은 수. `ambiguous`는 분모에서 빼고 센다.
  `no_candidate`로 잡힌 토큰은 **사람이 음성으로 확인한 적이 없어** 오탐이 아닌 "확인할 항목"이다.
  (b)의 양성 라벨 일부는 이름 비교로 만들어져 recall이 높게 나올 수 있다(ADR-014).
- 불확실 매칭 정책(`flag`/`ignore`, ADR-012)을 (b)에서 비교한다. 정책 결정은 이 러너가 하지 않는다.
test는 `--confirm-test`로 한 번만 돌리고 `RULES_TEST_RUNS_PATH`에 기록한다. 튜닝은 dev에서만 한다.
"""

import argparse
import csv
import json
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from flipfact import config
from flipfact.eval.metrics import wilson_interval
from flipfact.eval.normalize_gold import token_sha8
from flipfact.eval.rules_cases import AnnexCase, load_annex_cases
from flipfact.normalize.models import MatchResult
from flipfact.normalize.parser import IngredientToken
from flipfact.regulation.checker import RuleChecker, UncertainPolicy
from flipfact.regulation.models import TokenInput, TokenResult

STRICT = ("confirmed", "conditional")
LENIENT = ("confirmed", "conditional", "possible")


class Rate(BaseModel):
    hits: int
    total: int

    @property
    def value(self) -> float | None:
        return self.hits / self.total if self.total else None

    def text(self) -> str:
        if not self.total:
            return "해당 없음 (0건)"
        low, high = wilson_interval(self.hits, self.total)
        return f"{self.hits}/{self.total} = {self.value:.1%} (95% 구간 {low:.1%}~{high:.1%})"


def _found(result: TokenResult, rule_id: str) -> bool:
    return any(v.rule_id == rule_id for v in result.violations)


def evaluate_annex(cases: Sequence[AnnexCase], checker: RuleChecker) -> dict[str, Rate]:
    """별표 항목마다 이름 입력, CAS 입력으로 정답 항목이 결과에 나오는지 센다(별표별)."""
    counts: Counter[str] = Counter()
    for case in cases:
        name_result = checker.check([TokenInput(raw=case.name)]).tokens[0]
        counts[f"annex{case.annex}:name:total"] += 1
        counts[f"annex{case.annex}:name:hit"] += _found(name_result, case.rule_id)
        if case.cas:
            cas_results = checker.check([TokenInput(raw=cas) for cas in case.cas]).tokens
            counts[f"annex{case.annex}:cas:total"] += 1
            counts[f"annex{case.annex}:cas:hit"] += any(
                _found(r, case.rule_id) for r in cas_results
            )
    keys = sorted({k.rsplit(":", 1)[0] for k in counts})
    return {k: Rate(hits=counts[f"{k}:hit"], total=counts[f"{k}:total"]) for k in keys}


class LabelRow(BaseModel):
    product_id: str
    token_index: int
    token_sha8: str
    label: str
    expected_type: str
    group_key: str


def read_labels(path: Path, split: str) -> list[LabelRow]:
    with path.open(encoding="utf-8", newline="") as handle:
        return [
            LabelRow(
                product_id=r["product_id"],
                token_index=int(r["token_index"]),
                token_sha8=r["token_sha8"],
                label=r["label"],
                expected_type=r["expected_type"],
                group_key=r["group_key"],
            )
            for r in csv.DictReader(handle)
            if r["split"] == split
        ]


class ProductReport(BaseModel):
    strict_recall: Rate
    lenient_recall: Rate
    type_correct: Rate
    false_alarm_not_applicable: Rate
    ambiguous_excluded: int
    unverified_flags: int  # no_candidate인데 검사기가 잡은 토큰(사람이 확인할 항목)
    no_candidate_total: int
    missed_groups: list[str]


def _type_ok(label: LabelRow, result: TokenResult) -> bool:
    if label.expected_type == "prohibited_conditional":
        return result.status == "conditional"
    wanted = "prohibited" if label.expected_type == "prohibited" else "restricted"
    return any(v.type == wanted for v in result.violations)


def evaluate_products(
    labels: Sequence[LabelRow],
    tokens_by_product: Mapping[str, Sequence[IngredientToken]],
    matches: Mapping[tuple[str, int], MatchResult],
    checker: RuleChecker,
) -> ProductReport:
    """라벨의 모든 토큰을 검사기에 넣고 라벨과 비교한다. 토큰 해시가 다르면 에러다."""
    by_key = {(p, t.index): t for p, toks in tokens_by_product.items() for t in toks}
    pos = strict = lenient = typed = 0
    na_total = na_flag = ambiguous = unverified = nc_total = 0
    missed: Counter[str] = Counter()
    for label in labels:
        token = by_key[(label.product_id, label.token_index)]
        if token_sha8(token) != label.token_sha8:
            raise ValueError(f"토큰이 라벨과 다르다: {label.product_id}#{label.token_index}")
        match = matches.get((label.product_id, label.token_index))
        result = checker.check([TokenInput(raw=token.text, match=match)]).tokens[0]
        if label.label == "positive":
            pos += 1
            strict += result.status in STRICT
            lenient += result.status in LENIENT
            typed += result.status in LENIENT and _type_ok(label, result)
            if result.status not in LENIENT:
                missed[label.group_key] += 1
        elif label.label == "not_applicable":
            na_total += 1
            na_flag += result.status in LENIENT
        elif label.label == "ambiguous":
            ambiguous += 1
        else:
            nc_total += 1
            unverified += result.status in LENIENT
    return ProductReport(
        strict_recall=Rate(hits=strict, total=pos),
        lenient_recall=Rate(hits=lenient, total=pos),
        type_correct=Rate(hits=typed, total=lenient),
        false_alarm_not_applicable=Rate(hits=na_flag, total=na_total),
        ambiguous_excluded=ambiguous,
        unverified_flags=unverified,
        no_candidate_total=nc_total,
        missed_groups=sorted(missed),
    )


def format_report(
    split: str, annex: Mapping[str, Rate], products: Mapping[str, ProductReport]
) -> str:
    lines = [
        f"규정 검사 평가 split={split}",
        "",
        "(a) 별표 항목 (독립 검증 아님, 조회 경로의 재현율)",
    ]
    lines += [f"  {key}: {rate.text()}" for key, rate in annex.items()]
    lines += ["", "(b) 제품 토큰 라벨 (일부 양성은 이름 비교 라벨이라 recall이 높게 나올 수 있다)"]
    for policy, report in products.items():
        lines += [
            f"  불확실 매칭 정책={policy}",
            f"    양성 recall 엄격(confirmed·conditional): {report.strict_recall.text()}",
            f"    양성 recall 느슨(possible 포함): {report.lenient_recall.text()}",
            f"    잡은 것 중 유형 일치: {report.type_correct.text()}",
            f"    해당 없음 토큰을 잡은 수: {report.false_alarm_not_applicable.text()}",
            f"    후보 미검출 토큰 중 검사기가 잡은 것(사람 확인 필요): "
            f"{report.unverified_flags}/{report.no_candidate_total}",
            f"    제외한 ambiguous: {report.ambiguous_excluded}건",
            f"    놓친 묶음: {report.missed_groups or '없음'}",
        ]
    return "\n".join(lines)


def record_test_run(path: Path) -> None:
    from flipfact.eval.normalize import current_commit

    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        if new:
            writer.writerow(["time", "commit", "suite", "config"])
        frozen = {
            "uncertain_matches": "ignore (ADR-012, build_checker 기본값)",
            "rule_alias_min_key_length": config.RULE_ALIAS_MIN_KEY_LENGTH,
            "family_min_series_size": config.FAMILY_MIN_SERIES_SIZE,
            "embedding_model": config.EMBEDDING_MODEL,
            "embedding_threshold": config.EMBEDDING_THRESHOLD,
            "fuzzy_threshold": config.FUZZY_THRESHOLD,
            "eval_seed": config.RULES_EVAL_SEED,
            "product_seed": config.RULES_PRODUCT_SEED,
        }
        writer.writerow(
            [
                datetime.now().isoformat(timespec="seconds"),
                current_commit(),
                "rules",
                json.dumps(frozen, ensure_ascii=False, sort_keys=True),
            ]
        )


def build_matches(
    tokens_by_product: Mapping[str, Sequence[IngredientToken]], normalizer
) -> dict[tuple[str, int], MatchResult]:  # type: ignore[no-untyped-def]
    return {
        (pid, t.index): normalizer.match(t.text, t.alternatives)
        for pid, toks in tokens_by_product.items()
        for t in toks
    }


def main(argv: list[str] | None = None) -> None:
    from flipfact.eval.normalize import (
        configure_utf8_output,
        guard_test_run,
        require_clean_worktree,
    )

    parser = argparse.ArgumentParser(description="규정 검사 평가")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--confirm-test", action="store_true")
    parser.add_argument("--allow-rerun", action="store_true")
    args = parser.parse_args(argv)
    configure_utf8_output()
    if args.split == "test":
        guard_test_run(
            Path(config.RULES_TEST_RUNS_PATH), args.confirm_test, args.allow_rerun, "rules"
        )
        require_clean_worktree()
    print(run(args.split))
    if args.split == "test":
        record_test_run(Path(config.RULES_TEST_RUNS_PATH))


def run(split: str) -> str:
    from flipfact.clients.embedding import SentenceTransformerClient

    return format_report(split, *measure(split, SentenceTransformerClient(config.EMBEDDING_MODEL)))


def measure(split: str, embedder) -> tuple[dict[str, Rate], dict[str, ProductReport]]:  # type: ignore[no-untyped-def]
    """(a) 별표 집계와 (b) 정책별 제품 라벨 집계. 문자열 리포트와 통합 러너가 같이 쓴다."""
    from flipfact.eval.rules_products import read_product_list
    from flipfact.ingest.products import load_available_records
    from flipfact.normalize.embedding import EmbeddingMatcher
    from flipfact.normalize.exact import ExactMatcher
    from flipfact.normalize.fuzzy import FuzzyMatcher
    from flipfact.normalize.master import MasterTable
    from flipfact.normalize.parser import parse_ingredients
    from flipfact.normalize.pipeline import NormalizationPipeline
    from flipfact.regulation.factory import build_checker

    base = Path(config.NORMALIZE_EVAL_DIR)
    checker = build_checker()
    annex = evaluate_annex(load_annex_cases(split), checker)
    master = MasterTable()
    normalizer = NormalizationPipeline(
        [
            ExactMatcher(master),
            FuzzyMatcher(master),
            EmbeddingMatcher(master, embedder),
        ]
    )
    records = {r.product_id: r for r in load_available_records(Path(config.PRODUCTS_RAW_DIR))}
    tokens = {
        pid: parse_ingredients(records[pid].raw_text) for pid in read_product_list(base, split)
    }
    matches = build_matches(tokens, normalizer)
    labels = read_labels(Path(config.RULES_PRODUCT_LABELS_PATH), split)
    policies: tuple[UncertainPolicy, ...] = ("flag", "ignore")
    products = {
        policy: evaluate_products(labels, tokens, matches, build_checker(uncertain_matches=policy))
        for policy in policies
    }
    return annex, products


if __name__ == "__main__":
    main(sys.argv[1:])
