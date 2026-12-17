"""OCR 지표: 손으로 계산한 사례."""

import pytest

from flipfact.eval.ocr_gold import align
from flipfact.eval.ocr_metrics import (
    ImageGold,
    canonical,
    character_error_rate,
    score_image,
    summarize,
)
from flipfact.eval.ocr_runs import Prediction
from flipfact.normalize.models import MatchResult


class Aliases:
    """ "water"와 "aqua"를 같은 성분으로 보는 가짜 정규화기."""

    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        found = "1" if raw.casefold() in {"water", "aqua"} else None
        return MatchResult(raw=raw, ingredient_id=found, stage="none", score=0.0)


def _canon(name: str) -> str:
    return canonical(name, Aliases())


def _prediction(text: str, image_id: str = "i", **extra) -> Prediction:
    values = {"latency_seconds": 1.0, "cost_usd": 0.5, "input_sha256": "x"} | extra
    return Prediction(image_id=image_id, condition="a", text=text, **values)


def test_names_that_normalize_to_one_ingredient_count_as_the_same() -> None:
    gold = ImageGold(image_id="i", source="real", stratum="latin",
                     segments=align(["Aqua", "Glycerin"], ["Aqua", "Glycerin"]))  # fmt: skip

    score = score_image(_prediction("WATER, glycerin, Zzz"), gold, _canon)

    assert (score.tp, score.fp, score.fn) == (2, 1, 0)


def test_truncated_recall_and_fabrication_are_marked_per_image() -> None:
    gold = ImageGold(image_id="i", source="real", stratum="ko", truncated=["Aqua", "Kaolin"],
                     segments=align(["Aqua", "Kaolin"], ["Aqua", "Kaolin"]))  # fmt: skip

    score = score_image(_prediction("water, p, q, r"), gold, _canon)

    assert (score.truncated_hit, score.truncated_total) == (1, 2)
    assert score.fabricated


def test_character_error_rate_ignores_spaces_and_line_breaks() -> None:
    assert character_error_rate("정제수,\n글리 세린", "정제수,글리세린") == 0
    assert character_error_rate("abXd", "abcd") == pytest.approx(0.25)


def test_synthetic_images_are_scored_against_the_source_text() -> None:
    gold = ImageGold(image_id="s", source="synthetic", stratum="ko",
                     names=["Aqua", "Glycerin"], truth="Aqua, Glycerin")  # fmt: skip

    score = score_image(_prediction("Glycerin, Aqua", "s"), gold, _canon)

    assert (score.tp, score.fp, score.fn) == (2, 0, 0)
    assert score.cer is not None and score.cer > 0


def test_summary_keeps_real_and_synthetic_apart_and_adds_up_counts() -> None:
    def real(image_id: str, stratum: str, names: list[str], text: str, seconds: float):
        gold = ImageGold(image_id=image_id, source="real", stratum=stratum,
                         segments=align(names, names))  # fmt: skip
        return score_image(_prediction(text, image_id, latency_seconds=seconds), gold, _canon)

    synthetic = score_image(
        _prediction("zzz", "s", cost_usd=9.0),
        ImageGold(image_id="s", source="synthetic", stratum="ko", names=["A"], truth="A"),
        _canon,
    )
    scores = [
        real("k", "ko", ["A", "B", "C"], "A, B, C", 1.0),
        real("l", "latin", ["D"], "x", 3.0),
        synthetic,
    ]

    summary = summarize(scores)

    assert summary["real_f1"] == pytest.approx(2 * 3 / (2 * 3 + 1 + 1))
    assert (summary["real_f1_ko"], summary["real_f1_latin"]) == (1.0, 0.0)
    assert summary["synthetic_f1"] == 0.0
    assert summary["latency_p50"] == 2.0 and summary["latency_p95"] == 3.0
    assert summary["cost_per_image"] == 0.5
    assert summary["failed"] == 0


def test_hallucinations_are_names_unlike_anything_either_reader_saw() -> None:
    segments = align(["글리세린", "화피추출물"], ["글리세린", "회화추출물"])
    gold = ImageGold(image_id="i", source="real", stratum="ko", segments=segments)

    score = score_image(_prediction("글리세린, 화괴추출물, 세라마이드엔피"), gold, _canon)

    assert score.hallucinated == 1


def test_a_glued_reading_of_listed_ingredients_is_not_a_hallucination() -> None:
    gold = ImageGold(image_id="s", source="synthetic", stratum="ko",
                     names=["부틸렌글라이콜", "페녹시에탄올"], truth="x")  # fmt: skip

    score = score_image(_prediction("부틸렌글라이콜 페녹시에탄올", "s"), gold, _canon)

    assert score.hallucinated == 0


def test_summary_counts_hallucinations_by_language_and_source() -> None:
    def scored(image_id: str, source: str, stratum: str, text: str):
        extra = {"names": ["Aqua"], "truth": "Aqua"} if source == "synthetic" else {}
        segments = None if source == "synthetic" else align(["Aqua"], ["Aqua"])
        gold = ImageGold(image_id=image_id, source=source, stratum=stratum,
                         segments=segments, **extra)  # fmt: skip
        return score_image(_prediction(text, image_id), gold, _canon)

    summary = summarize([
        scored("k", "real", "ko", "Aqua, Zzzzzz"),
        scored("l", "real", "latin", "Aqua, Qqqqqq, Wwwwww"),
        scored("s", "synthetic", "ko", "Aqua"),
    ])  # fmt: skip

    assert summary["hallucinated_ko"] == 1
    assert summary["hallucinated_latin"] == 2
    assert summary["hallucinated_synthetic"] == 0
