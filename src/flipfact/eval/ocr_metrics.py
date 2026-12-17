"""OCR 지표 (ADR-032). 성분은 정규화한 ID로, 마스터에 없으면 이름 글자로 비교한다."""

import math
import statistics
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Literal, Protocol

from pydantic import BaseModel
from rapidfuzz.distance import Levenshtein

from flipfact import config
from flipfact.eval.ocr_gold import Score, Segment, ingredient_names, score_against, score_names
from flipfact.eval.ocr_runs import Prediction
from flipfact.normalize.models import MatchResult
from flipfact.normalize.parser import parse_ingredients
from flipfact.ocr.section import extract_ingredient_section

Canon = Callable[[str], str]


class Normalizer(Protocol):
    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult: ...


class ImageGold(BaseModel):
    image_id: str
    source: Literal["real", "synthetic"]
    stratum: str  # ko | latin
    segments: list[Segment] | None = None  # 실제 사진: 실버 라벨
    names: list[str] | None = None  # 합성: 원문 성분
    truth: str | None = None  # 합성: 원문 (CER)
    truncated: list[str] = []


class ImageScore(Score):
    image_id: str
    source: str
    stratum: str
    cer: float | None = None
    latency_seconds: float
    cost_usd: float
    failed: bool
    fabricated: bool


def canonical(name: str, normalizer: Normalizer) -> str:
    tokens = parse_ingredients(name)
    alternatives = tokens[0].alternatives if len(tokens) == 1 else ()
    found = normalizer.match(name, alternatives).ingredient_id
    return f"id:{found}" if found else name


def character_error_rate(predicted: str, truth: str) -> float:
    """공백과 줄바꿈은 빼고 센다(라벨의 줄바꿈 위치는 원문에 없다)."""

    def squeeze(text: str) -> str:
        return "".join(unicodedata.normalize("NFC", text).split())

    expected = squeeze(truth)
    return Levenshtein.distance(squeeze(predicted), expected) / max(1, len(expected))


def score_image(prediction: Prediction, gold: ImageGold, canon: Canon) -> ImageScore:
    predicted = [canon(n) for n in ingredient_names(prediction.text)] if prediction.text else []
    cer = None
    if gold.segments is not None:
        segments = [
            s if s.options else s.model_copy(update={"names": (canon(s.names[0]),)})
            for s in gold.segments
        ]
        score = score_against(predicted, segments)
    else:
        assert gold.names is not None and gold.truth is not None
        score = score_names(predicted, [canon(n) for n in gold.names])
        cer = character_error_rate(extract_ingredient_section(prediction.text), gold.truth)
    cut = Counter(map(canon, gold.truncated))
    precision = score.tp / (score.tp + score.fp) if score.tp + score.fp else 1.0
    return ImageScore(
        **score.model_dump(exclude={"truncated_hit", "truncated_total"}),
        truncated_hit=sum((cut & Counter(predicted)).values()),
        truncated_total=len(gold.truncated),
        image_id=gold.image_id,
        source=gold.source,
        stratum=gold.stratum,
        cer=cer,
        latency_seconds=prediction.latency_seconds,
        cost_usd=prediction.cost_usd,
        failed=prediction.error is not None or not predicted,
        fabricated=precision < config.OCR_FABRICATED_PRECISION
        and score.fp >= config.OCR_FABRICATED_MIN_EXTRA,
    )


def _micro(scores: Sequence[ImageScore]) -> dict[str, float | None]:
    if not scores:
        return {"f1": None, "precision": None, "recall": None}
    tp, fp, fn = (sum(getattr(s, k) for s in scores) for k in ("tp", "fp", "fn"))
    total = Score(tp=tp, fp=fp, fn=fn)
    return {
        "f1": total.f1,
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / (tp + fn) if tp + fn else 0.0,
    }


def summarize(scores: Sequence[ImageScore]) -> dict[str, float | None]:
    """지연과 비용은 실제 사진 기준이다(합성은 크기가 달라 섞지 않는다)."""
    real = [s for s in scores if s.source == "real"]
    synthetic = [s for s in scores if s.source == "synthetic"]
    latencies = sorted(s.latency_seconds for s in real)
    cut = sum(s.truncated_total for s in real)
    overall = _micro(real)
    return {
        "real_f1": overall["f1"],
        "real_precision": overall["precision"],
        "real_recall": overall["recall"],
        "real_f1_ko": _micro([s for s in real if s.stratum == "ko"])["f1"],
        "real_f1_latin": _micro([s for s in real if s.stratum == "latin"])["f1"],
        "synthetic_f1": _micro(synthetic)["f1"],
        "synthetic_cer": statistics.mean(s.cer for s in synthetic) if synthetic else None,
        "truncated_recall": sum(s.truncated_hit for s in real) / cut if cut else None,
        "fabricated": float(sum(s.fabricated for s in scores)),
        "failed": float(sum(s.failed for s in scores)),
        "latency_p50": statistics.median(latencies) if latencies else None,
        "latency_p95": latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else None,
        "cost_per_image": statistics.mean(s.cost_usd for s in real) if real else None,
    }
