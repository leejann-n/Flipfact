# ruff: noqa: E501  (한국어 설명 줄 길이)
"""LLM이 필요 없는 평가 suite를 **집계값**으로 돌려주는 함수들. 통합 러너와 게이트가 같이 쓴다.

계산은 기존 runner의 함수를 그대로 부른다(지표 정의가 둘이 되지 않게). 문항별 정오는 돌려주지 않는다:
게이트가 test를 반복해 읽어도 튜닝의 단서가 나오지 않게 한다(ADR-024).
"""

import json
from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from flipfact import config

NORMALIZE_STAGES = ["exact", "fuzzy", "embedding"]


class SuiteResult(BaseModel):
    suite: str
    split: str | None  # None: 분할이 없는 suite
    metrics: dict[str, float | None]
    counts: dict[str, str] = Field(default_factory=dict)  # 지표별 "맞음/전체" 표시


class Context:
    """여러 suite가 함께 쓰는 비싼 객체. 처음 쓸 때 만든다."""

    @cached_property
    def embedder(self) -> Any:
        from flipfact.clients.embedding import SentenceTransformerClient

        return SentenceTransformerClient(config.EMBEDDING_MODEL)


def missing_data(suite: str) -> str | None:
    """이 suite를 돌릴 로컬 데이터가 없으면 무엇이 없는지 말한다."""
    if suite == "ocr":
        if not config.DB_PATH.exists():
            return f"DB 없음({config.DB_PATH.as_posix()})"
        if not any(Path(config.NORMALIZE_EVAL_DIR).glob("*/ocr_runs/*.jsonl")):
            return "OCR 실행 결과 없음(scripts/ocr_run.py)"
    if suite in ("normalize", "rules", "report_fixture", "allergy") and not config.DB_PATH.exists():
        return f"DB 없음({config.DB_PATH.as_posix()})"
    if suite in ("normalize", "rules") and not (
        config.PRODUCTS_RAW_DIR.exists() and any(config.PRODUCTS_RAW_DIR.iterdir())
    ):
        return f"제품 원문 없음({config.PRODUCTS_RAW_DIR.as_posix()})"
    return None


def _ratio(hits: int, total: int) -> str:
    return f"{hits}/{total}"


def normalize(context: Context, split: str) -> SuiteResult:
    from flipfact.eval.normalize import (
        build_items,
        build_matchers,
        evaluate,
        group_summary,
        summarize,
    )
    from flipfact.eval.normalize_gold import read_labels
    from flipfact.ingest.products import load_available_records
    from flipfact.normalize.master import MasterTable
    from flipfact.normalize.pipeline import NormalizationPipeline

    labels = read_labels(Path(config.NORMALIZE_EVAL_DIR) / "normalize_labels.csv")
    items = build_items(split, load_available_records(config.PRODUCTS_RAW_DIR), labels)
    rows = evaluate(items, NormalizationPipeline(build_matchers(NORMALIZE_STAGES, MasterTable())))
    groups = {
        "accuracy": summarize(rows),
        **{f"accuracy_{k}": v for k, v in group_summary(rows, lambda r: r.item.language).items()},
    }
    return SuiteResult(
        suite="normalize",
        split=split,
        metrics={k: v["accuracy"] for k, v in groups.items()},
        counts={k: _ratio(v["correct"], v["n"]) for k, v in groups.items()},
    )


def rules(context: Context, split: str) -> SuiteResult:
    """불확실 매칭 정책은 채택한 `ignore`(ADR-012)만 쓴다."""
    from flipfact.eval.rules_run import measure

    annex, products = measure(split, context.embedder)
    report = products["ignore"]
    hits, total = sum(r.hits for r in annex.values()), sum(r.total for r in annex.values())
    rates = {
        "strict_recall": report.strict_recall,
        "lenient_recall": report.lenient_recall,
        "type_correct": report.type_correct,
    }
    return SuiteResult(
        suite="rules",
        split=split,
        metrics={
            "annex_recall": hits / total if total else None,
            **{k: r.value for k, r in rates.items()},
        },
        counts={
            "annex_recall": _ratio(hits, total),
            **{k: _ratio(r.hits, r.total) for k, r in rates.items()},
        },
    )


def retrieval(context: Context, split: str) -> SuiteResult:
    """주 평가 조건(청킹 section, 성분 필터 + 섹션 라우팅)만 잰다(ADR-017)."""
    from flipfact.eval.retrieval_gold import load_gold
    from flipfact.eval.retrieval_run import evaluate

    items = load_gold(Path(config.NORMALIZE_EVAL_DIR), split, include_extra=True)
    answerable = [i for i in items if not i.expect_abstain]
    abstain = [i for i in items if i.expect_abstain]
    scores = evaluate(answerable, context.embedder, "section", use_filter=True, route=True)
    declined = evaluate(abstain, context.embedder, "section", use_filter=True, route=True)
    metrics = {k: scores[k] for k in ("hit@1", "recall@5", "mrr")}
    metrics["abstain_accuracy"] = declined["abstain_accuracy"]
    # hit@1과 기권 정확도는 비율이라 "맞음/전체"로, recall@5와 MRR은 평균이라 문항 수만 적는다.
    counts = {k: f"{len(answerable)}문항" for k in ("recall@5", "mrr")}
    counts["hit@1"] = _ratio(round(metrics["hit@1"] * len(answerable)), len(answerable))
    declined_hits = round(metrics["abstain_accuracy"] * len(abstain))
    counts["abstain_accuracy"] = _ratio(declined_hits, len(abstain))
    return SuiteResult(suite="retrieval", split=split, metrics=metrics, counts=counts)


def regulation_parse(context: Context | None = None, split: str | None = None) -> SuiteResult:
    """Phase 01 대조 시트의 집계(`metrics.json`)를 읽는다. 분할이 없고 게이트도 없다(ADR-007)."""
    data = json.loads((config.REGULATION_PARSE_DIR / "metrics.json").read_text(encoding="utf-8"))
    sample = data["일치 표본"]
    before = data["가중 추정 정확도"]["보정 전(수정 전 결함 포함)"]
    return SuiteResult(
        suite="regulation_parse",
        split=None,
        metrics={
            "point_accuracy_before_fix": before["점추정"],
            "conservative_lower_before_fix": before["보수적 하한"],
            "sample_accuracy": sample["맞음"] / sample["표본"],
            "sample_wilson_low": sample["wilson95"][0],
            "sample_wilson_high": sample["wilson95"][1],
        },
        counts={
            "sample_accuracy": _ratio(sample["맞음"], sample["표본"]),
            "point_accuracy_before_fix": f"{data['전체 항목']}항목",
        },
    )


def report_fixture(context: Context, split: str) -> SuiteResult:
    """리포트 케이스의 선언이 지금의 분석 결과와 여전히 맞는지(LLM 없음). dev·test를 함께 센다."""
    from flipfact.agent.factory import build_agent_deps
    from flipfact.agent.tools import (
        check_tokens,
        extract_tokens,
        normalize_tokens,
        retrieve_knowledge,
    )
    from flipfact.eval.report_cases import load_report_cases, validate_case

    deps = build_agent_deps(None, None)
    cases = [c for s in ("dev", "test") for c in load_report_cases(config.NORMALIZE_EVAL_DIR, s)]
    matched = 0
    for case in cases:
        tokens = extract_tokens(case.ingredients_text)
        analysis = check_tokens(tokens, normalize_tokens(tokens, deps.normalizer), deps.checker)
        matched += not validate_case(case, retrieve_knowledge(analysis, deps.retriever))
    return SuiteResult(
        suite="report_fixture",
        split=None,
        metrics={"cases_matching": matched / len(cases)},
        counts={"cases_matching": _ratio(matched, len(cases))},
    )


def ocr(context: Context, split: str) -> SuiteResult:
    """저장해 둔 OCR 결과를 채점한다(호출 없음, ADR-032). 지표 이름은 `조건/지표`."""
    from functools import lru_cache

    from flipfact.eval.normalize import build_matchers
    from flipfact.eval.ocr_data import evaluate_conditions, load_gold, read_predictions
    from flipfact.eval.ocr_metrics import canonical
    from flipfact.normalize.master import MasterTable
    from flipfact.normalize.pipeline import NormalizationPipeline

    normalizer = NormalizationPipeline(build_matchers(NORMALIZE_STAGES, MasterTable()))
    canon = lru_cache(maxsize=None)(lambda name: canonical(name, normalizer))
    scored = evaluate_conditions(load_gold(split), read_predictions(split), canon)
    metrics, counts = {}, {}
    for name, (summary, scores) in scored.items():
        metrics |= {f"{name}/{k}": v for k, v in summary.items()}
        real = sum(s.source == "real" for s in scores)
        counts[f"{name}/real_f1"] = f"실제 {real}장, 합성 {len(scores) - real}장"
    return SuiteResult(suite="ocr", split=split, metrics=metrics, counts=counts)


def allergy_metrics(cases: list, predictor: Callable, split: str = "test") -> SuiteResult:  # type: ignore[type-arg]
    """알레르기 test의 게이트 지표: 찾은 비율(1 − 엄격 미탐)과 오탐 없음 비율. 사례별 정오는 담지 않는다."""
    from flipfact.eval.allergy_run import score

    result = score(cases, predictor)
    found = result.n_pos - result.misses
    clean = result.n_neg - result.false_alarms
    return SuiteResult(
        suite="allergy",
        split=split,
        metrics={"found_rate": found / result.n_pos, "no_false_alarm_rate": clean / result.n_neg},
        counts={
            "found_rate": _ratio(found, result.n_pos),
            "no_false_alarm_rate": _ratio(clean, result.n_neg),
        },
    )


def allergy(context: Context, split: str) -> SuiteResult:
    """운영과 같은 정규화기로 알레르기 판정을 잰다(ADR-044). 정책은 동점 처리로 정한 기본값이다."""
    from flipfact.eval.allergy_run import NormalizerPredictor, load_cases
    from flipfact.normalize.master import MasterTable
    from flipfact.normalize.pipeline import NormalizationPipeline
    from flipfact.personalize.allergy import AllergyPolicy, SameIngredient

    master = MasterTable()
    matchers = build_matchers_with(context.embedder, master)
    predictor = NormalizerPredictor(
        NormalizationPipeline(matchers), AllergyPolicy(), SameIngredient.from_db(config.DB_PATH)
    )
    return allergy_metrics(load_cases(split), predictor, split)


def build_matchers_with(embedder: Any, master: Any) -> list:  # type: ignore[type-arg]
    """운영(`agent/factory.py`)과 같은 순서의 매처: exact → fuzzy → embedding."""
    from flipfact.normalize.embedding import EmbeddingMatcher
    from flipfact.normalize.exact import ExactMatcher
    from flipfact.normalize.fuzzy import FuzzyMatcher

    return [ExactMatcher(master), FuzzyMatcher(master), EmbeddingMatcher(master, embedder)]


Runner = Callable[[Context, str], SuiteResult]
