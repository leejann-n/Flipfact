"""OCR 지표 (ADR-032). 성분은 정규화한 ID로, 마스터에 없으면 이름 글자로 비교한다."""

import math
import statistics
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Literal, Protocol

from pydantic import BaseModel
from rapidfuzz import fuzz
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
    hallucinated: int  # 어느 읽기와도 닮지 않은 성분 수 (ADR-032)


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


def _jamo(name: str) -> str:
    """한글은 자모로 풀어 비교한다(글자 하나가 틀려도 닮은 것으로 본다)."""
    return "".join(unicodedata.normalize("NFD", name).casefold().split())


def _references(gold: ImageGold) -> list[str]:
    """라벨에 있을 수 있는 이름: 정답과, 실버 라벨에서 두 모델이 다르게 읽은 것 모두."""
    if gold.segments is None:
        return list(gold.names or [])
    names = [n for s in gold.segments for n in s.names]
    return names + [n for s in gold.segments for o in s.options or () for n in ingredient_names(o)]


def count_hallucinations(predicted: Sequence[str], references: Sequence[str], canon: Canon) -> int:
    known = {canon(r) for r in references}
    shapes = [_jamo(r) for r in references]
    shortest = config.OCR_HALLUCINATION_MIN_CONTAINED

    def seen(name: str) -> bool:
        if canon(name) in known:
            return True
        shape = _jamo(name)
        return any(
            fuzz.ratio(shape, other) >= config.OCR_HALLUCINATION_MIN_SIMILARITY
            or (len(other) >= shortest and other in shape)  # 여러 성분이 뭉쳐 읽힌 것
            for other in shapes
        )

    return sum(not seen(name) for name in predicted)


def score_image(prediction: Prediction, gold: ImageGold, canon: Canon) -> ImageScore:
    read = ingredient_names(prediction.text) if prediction.text else []
    predicted = [canon(n) for n in read]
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
        hallucinated=count_hallucinations(read, _references(gold), canon),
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
    groups = {
        "ko": [s for s in real if s.stratum == "ko"],
        "latin": [s for s in real if s.stratum == "latin"],
        "synthetic": synthetic,
    }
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
        **{f"hallucinated_{k}": float(sum(s.hallucinated for s in v)) for k, v in groups.items()},
        "fabricated": float(sum(s.fabricated for s in scores)),
        "failed": float(sum(s.failed for s in scores)),
        "latency_p50": statistics.median(latencies) if latencies else None,
        "latency_p95": latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else None,
        "cost_per_image": statistics.mean(s.cost_usd for s in real) if real else None,
    }
