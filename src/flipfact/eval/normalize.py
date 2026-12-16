# ruff: noqa: E501  (한국어 설명 줄 길이)
"""정규화 평가 러너: `uv run python -m flipfact.eval.normalize --split dev|test [--stress]`.

- 실제 평가셋(정답 라벨)과 합성 스트레스 테스트를 **따로** 평가하고 따로 출력한다. 합치지 않는다.
- 단계별(exact → +fuzzy → +embedding) 누적 정확도와 단계별 기여도, 오매칭 목록을 낸다.
- 정답 판정: `ingredient`는 예측 id가 정답 id 중 하나, `not_in_master`·`not_an_ingredient`는 "매칭 없음".
  `parse_error`·`ambiguous`는 분모에서 빼고 건수만 센다. (EVAL_PLAN)
- **test는 한 번만** 돌린다. `--confirm-test`가 없으면 거부하고, 실행하면 `data/eval/test_runs.csv`에 기록한다.
  이미 기록이 있으면 `--allow-rerun` 없이는 거부한다. (튜닝은 dev에서만)
"""

import argparse
import csv
import json
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from flipfact import config
from flipfact.config import (
    NORMALIZE_EVAL_DIR,
    NORMALIZE_RESULTS_DIR,
    NORMALIZE_TEST_RUNS_PATH,
    PRODUCTS_RAW_DIR,
    STRESS_DIR,
)
from flipfact.eval.normalize_gold import (
    EXCLUDED_FROM_ACCURACY,
    INGREDIENT,
    GoldLabel,
    check_group,
    read_labels,
    verify_labels,
)
from flipfact.eval.normalize_split import brand_of, read_split
from flipfact.eval.normalize_stress import cases_path, read_cases
from flipfact.ingest.products import ProductRecord, load_available_records
from flipfact.normalize.exact import ExactMatcher
from flipfact.normalize.fuzzy import FuzzyMatcher
from flipfact.normalize.master import MasterTable
from flipfact.normalize.models import MatchResult
from flipfact.normalize.parser import IngredientToken, parse_ingredients
from flipfact.normalize.pipeline import Matcher, NormalizationPipeline

STAGE_ORDER = ("exact", "fuzzy", "embedding")


def _embedding_matcher(master: MasterTable) -> Matcher:
    """모델을 불러오고 색인을 만드는 비용이 커서 이 단계를 쓸 때만 가져온다."""
    from flipfact.clients.embedding import SentenceTransformerClient
    from flipfact.config import EMBEDDING_MODEL
    from flipfact.normalize.embedding import EmbeddingMatcher

    return EmbeddingMatcher(master, SentenceTransformerClient(EMBEDDING_MODEL))


def build_matchers(names: list[str], master: MasterTable) -> list[Matcher]:
    """단계 이름 → 매처. 아직 만들지 않은 단계는 에러로 알린다."""
    factories: dict[str, Callable[[MasterTable], Matcher]] = {
        "exact": ExactMatcher,
        "fuzzy": FuzzyMatcher,
        "embedding": _embedding_matcher,
    }
    matchers: list[Matcher] = []
    for name in names:
        if name not in factories:
            raise SystemExit(f"아직 구현되지 않은 단계: {name}")
        matchers.append(factories[name](master))
    return matchers


@dataclass(frozen=True)
class EvalItem:
    label: GoldLabel
    token: IngredientToken
    language: str
    brand: str


@dataclass(frozen=True)
class EvalRow:
    item: EvalItem
    result: MatchResult
    correct: bool | None  # None = 정확도 분모에서 제외


def is_correct(label: GoldLabel, result: MatchResult) -> bool | None:
    if label.kind in EXCLUDED_FROM_ACCURACY:
        return None
    if label.kind == INGREDIENT:
        return result.ingredient_id in label.ingredient_ids
    return result.ingredient_id is None  # not_in_master, not_an_ingredient


def build_items(
    split: str, records: list[ProductRecord], labels: list[GoldLabel]
) -> list[EvalItem]:
    wanted = set(read_split(Path(NORMALIZE_EVAL_DIR), split))
    by_id = {r.product_id: r for r in records if r.product_id in wanted}
    missing = wanted - set(by_id)
    if missing:
        raise SystemExit(f"로컬 원문이 없는 제품: {sorted(missing)} (브랜드 원문은 로컬 전용이다)")
    tokens = {pid: parse_ingredients(r.raw_text) for pid, r in by_id.items()}
    split_labels = [lab for lab in labels if lab.split == split]
    problems = verify_labels(split_labels, tokens)
    if problems:
        raise SystemExit(f"라벨과 파서 결과가 어긋남: {problems[:5]}")
    return [
        EvalItem(
            lab,
            tokens[lab.product_id][lab.token_index],
            by_id[lab.product_id].language,
            brand_of(by_id[lab.product_id]),
        )
        for lab in split_labels
    ]


def evaluate(items: list[EvalItem], pipeline: NormalizationPipeline) -> list[EvalRow]:
    rows = []
    for item in items:
        result = pipeline.match(item.token.text, tuple(item.token.alternatives))
        rows.append(EvalRow(item, result, is_correct(item.label, result)))
    return rows


def summarize(rows: list[EvalRow]) -> dict[str, float | int | None]:
    scored = [r for r in rows if r.correct is not None]
    correct = sum(bool(r.correct) for r in scored)
    return {
        "n": len(scored),
        "correct": correct,
        "accuracy": correct / len(scored) if scored else None,
        "excluded": len(rows) - len(scored),
        "uncertain": sum(r.result.is_uncertain for r in scored),
        "unmatched": sum(r.result.ingredient_id is None for r in scored),
    }


def group_summary(rows: list[EvalRow], key: Callable[[EvalRow], str]) -> dict[str, dict]:
    groups: dict[str, list[EvalRow]] = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return {name: summarize(group) for name, group in sorted(groups.items())}


def stage_contribution(rows: list[EvalRow]) -> dict[str, dict[str, int]]:
    """최종 파이프라인에서 어느 단계가 결정했고 그중 몇 개가 맞았는가."""
    out: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        if row.correct is None:
            continue
        out[row.result.stage]["decided"] += 1
        out[row.result.stage]["correct"] += int(row.correct)
    return {stage: dict(counter) for stage, counter in out.items()}


def mismatches(rows: list[EvalRow], master: MasterTable) -> list[dict[str, str]]:
    out = []
    for row in rows:
        if row.correct is not False:
            continue
        label = row.item.label
        out.append(
            {
                "product_id": label.product_id,
                "token_index": str(label.token_index),
                "token": row.item.token.text,
                "kind": label.kind,
                "gold": "|".join(master.names.get(i, i) for i in label.ingredient_ids),
                "pred": master.names.get(row.result.ingredient_id or "", "") or "(없음)",
                "stage": row.result.stage,
                "score": f"{row.result.score:.3f}",
                "uncertain": str(row.result.is_uncertain),
            }
        )
    return out


def pct(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.1f}%"


def real_report(split: str, stage_names: list[str], master: MasterTable) -> str:
    labels = read_labels(Path(NORMALIZE_EVAL_DIR) / "normalize_labels.csv")
    items = build_items(split, load_available_records(PRODUCTS_RAW_DIR), labels)
    lines = [
        f"## 실제 평가셋 ({split}, 라벨 {len(items)}행)",
        "",
        "### 단계별 누적 정확도",
        "",
        "| 파이프라인 | 정확도 | 맞음/전체 | 제외 | 불확실 | 매칭없음 |",
        "|---|---|---|---|---|---|",
    ]
    final_rows: list[EvalRow] = []
    all_matchers = build_matchers(stage_names, master)  # 모델·색인은 한 번만 만든다
    for k in range(1, len(stage_names) + 1):
        names = stage_names[:k]
        rows = evaluate(items, NormalizationPipeline(all_matchers[:k]))
        s = summarize(rows)
        lines.append(
            f"| {' + '.join(names)} | {pct(s['accuracy'])} | {s['correct']}/{s['n']} | {s['excluded']} | {s['uncertain']} | {s['unmatched']} |"
        )
        final_rows = rows
    lines += [
        "",
        "### 최종 파이프라인의 단계별 기여도",
        "",
        "| 결정한 단계 | 건수 | 그중 맞음 |",
        "|---|---|---|",
    ]
    for stage, c in stage_contribution(final_rows).items():
        lines.append(f"| {stage} | {c['decided']} | {c['correct']} |")
    for title, key in (
        ("언어별", lambda r: r.item.language),
        ("브랜드별", lambda r: r.item.brand),
        ("라벨 확인 출처별", lambda r: check_group(r.item.label)),
    ):
        lines += [
            "",
            f"### {title} 정확도",
            "",
            "| 구분 | 정확도 | 맞음/전체 | 제외 |",
            "|---|---|---|---|",
        ]
        for name, s in group_summary(final_rows, key).items():
            lines.append(
                f"| {name} | {pct(s['accuracy'])} | {s['correct']}/{s['n']} | {s['excluded']} |"
            )
    out = mismatches(final_rows, master)
    path = Path(NORMALIZE_RESULTS_DIR) / f"normalize_{split}_mismatches.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(out[0]) if out else ["none"], lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(out)
    lines += ["", f"오매칭 {len(out)}건은 `{path}`에 저장했다. (브랜드 원문 포함, gitignore)"]
    return "\n".join(lines)


def stress_report(split: str, stage_names: list[str], master: MasterTable) -> str:
    cases = read_cases(cases_path(Path(STRESS_DIR), split))
    types = list(dict.fromkeys(c.perturbation for c in cases))
    table: dict[str, dict[str, float]] = {t: {} for t in types}
    final_hits: dict[str, Counter] = {t: Counter() for t in types}
    all_matchers = build_matchers(stage_names, master)
    for k in range(1, len(stage_names) + 1):
        pipeline = NormalizationPipeline(all_matchers[:k])
        for perturbation in types:
            subset = [c for c in cases if c.perturbation == perturbation]
            results = [(c, pipeline.match(c.text)) for c in subset]
            table[perturbation][" + ".join(stage_names[:k])] = sum(
                r.ingredient_id == (c.ingredient_id or None) for c, r in results
            ) / len(subset)
            if k == len(stage_names):
                for c, r in results:
                    final_hits[perturbation][
                        r.stage if r.ingredient_id == (c.ingredient_id or None) else "wrong_or_none"
                    ] += 1
    columns = [" + ".join(stage_names[:k]) for k in range(1, len(stage_names) + 1)]
    lines = [
        f"## 합성 스트레스 테스트 ({split}, {len(cases)}건) — 실제 평가셋과 합치지 않는다 (ADR-008)",
        "",
        "| 변형 유형 | " + " | ".join(columns) + " |",
        "|---|" + "---|" * len(columns),
    ]
    for perturbation in types:
        lines.append(
            f"| {perturbation} | " + " | ".join(pct(table[perturbation][c]) for c in columns) + " |"
        )
    lines += [
        "",
        "합성 오류는 실제 오류 분포가 아니다. 단계별 능력을 보는 용도이며 실제 정확도의 예측치가 아니다.",
    ]
    return "\n".join(lines)


def current_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except Exception:
        return "unknown"


def worktree_is_clean() -> bool:
    """커밋하지 않은 변경이 없는가. 있으면 기록한 커밋 SHA가 실행한 코드를 설명하지 못한다."""
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain"], capture_output=True, text=True, check=True
        ).stdout
    except Exception:
        return False
    return not out.strip()


def require_clean_worktree() -> None:
    if not worktree_is_clean():
        raise SystemExit(
            "작업 트리가 깨끗하지 않다. test는 기록한 커밋 SHA가 실행한 코드와 같아야 하므로 "
            "먼저 커밋한다."
        )


def guard_test_run(path: Path, confirm: bool, allow_rerun: bool, suite: str) -> None:
    if not confirm:
        raise SystemExit(
            "test는 튜닝에 쓰지 않는다. 최종 보고용으로 정말 돌릴 때만 --confirm-test를 붙인다."
        )
    if path.exists() and not allow_rerun:
        with path.open(encoding="utf-8", newline="") as f:
            if any(r["suite"] == suite for r in csv.DictReader(f)):
                raise SystemExit(
                    f"test({suite})는 이미 실행한 기록이 있다. 다시 돌리면 test가 아니게 된다. 정말 필요하면 --allow-rerun"
                )


def frozen_config() -> dict[str, str | float | int]:
    """test를 보는 시점에 적용된 매처 설정. 결과를 바꾸는 값(임계값, 불확실 표시 기준)을 모두 담는다."""
    return {
        "fuzzy_scorer": config.FUZZY_SCORER,
        "fuzzy_threshold": config.FUZZY_THRESHOLD,
        "fuzzy_min_key_length": config.FUZZY_MIN_KEY_LENGTH,
        "fuzzy_margin": config.FUZZY_MARGIN,
        "fuzzy_uncertain_band": config.FUZZY_UNCERTAIN_BAND,
        "embedding_model": config.EMBEDDING_MODEL,
        "embedding_threshold": config.EMBEDDING_THRESHOLD,
        "embedding_margin": config.EMBEDDING_MARGIN,
        "embedding_uncertain_band": config.EMBEDDING_UNCERTAIN_BAND,
    }


def record_test_run(path: Path, suite: str, stages: list[str]) -> None:
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        if new:
            writer.writerow(["time", "commit", "suite", "stages", "config"])
        writer.writerow(
            [
                datetime.now().isoformat(timespec="seconds"),
                current_commit(),
                suite,
                "+".join(stages),
                json.dumps(frozen_config(), ensure_ascii=False, sort_keys=True),
            ]
        )


def configure_utf8_output() -> None:
    """리포트의 `—`·한글이 Windows 콘솔(cp949)에서 UnicodeEncodeError를 내지 않게 UTF-8로 출력한다.

    출력이 깨지면 test 결과를 계산하고도 못 보여주고 실행 기록도 남지 않으므로 평가 전에 맞춘다.
    reconfigure가 없는 스트림(테스트의 capture 등)은 그대로 둔다.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="정규화 평가")
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument(
        "--stages", default="exact", help="쉼표로 구분한 단계 (exact,fuzzy,embedding)"
    )
    parser.add_argument(
        "--stress", action="store_true", help="실제 평가셋 대신 합성 스트레스 테스트를 평가"
    )
    parser.add_argument("--confirm-test", action="store_true")
    parser.add_argument("--allow-rerun", action="store_true")
    args = parser.parse_args(argv)
    configure_utf8_output()
    stage_names = args.stages.split(",")
    suite = "stress" if args.stress else "real"
    if args.split == "test":
        guard_test_run(Path(NORMALIZE_TEST_RUNS_PATH), args.confirm_test, args.allow_rerun, suite)
    master = MasterTable()
    print((stress_report if args.stress else real_report)(args.split, stage_names, master))
    if args.split == "test":
        record_test_run(Path(NORMALIZE_TEST_RUNS_PATH), suite, stage_names)


if __name__ == "__main__":
    main(sys.argv[1:])
