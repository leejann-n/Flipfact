"""OCR 후보를 조건별로 돌리고 결과를 남긴다 (Phase 06 U8·U9, ADR-032).

모델에 들어가는 이미지가 이미 돌린 조건과 똑같으면 다시 부르지 않고 그 결과를 옮겨 적는다.
"""

import hashlib
import time
from collections.abc import Callable, Sequence
from typing import Literal

from PIL import Image
from pydantic import BaseModel

from flipfact import config
from flipfact.clients.llm import LLMRefusalError, LLMTruncatedError
from flipfact.ocr.base import OcrEngine, OcrOutput
from flipfact.ocr.preprocess import deskew, enhance_contrast, limit_long_edge


class Condition(BaseModel):
    name: str
    family: Literal["a", "b", "c"]
    max_edge: int | None = None  # 긴 변을 이 크기로 줄인다. None이면 원본
    preprocess: Literal["none", "contrast", "deskew"] = "none"
    use_cls: bool = True  # RapidOCR의 방향 분류기


_LIMIT = config.OCR_VISION_MAX_EDGE_PX
CONDITIONS = {
    c.name: c
    for c in (
        Condition(name="a", family="a"),
        Condition(name="a-nocls", family="a", use_cls=False),
        Condition(name="a-2576", family="a", max_edge=_LIMIT),
        Condition(name="a-contrast", family="a", preprocess="contrast"),
        Condition(name="a-deskew", family="a", preprocess="deskew"),
        Condition(name="b", family="b", max_edge=_LIMIT),
        Condition(name="b-original", family="b"),
        Condition(name="b-contrast", family="b", max_edge=_LIMIT, preprocess="contrast"),
        Condition(name="b-deskew", family="b", max_edge=_LIMIT, preprocess="deskew"),
        Condition(name="c", family="c"),
    )
}
_PREPROCESS = {"none": lambda image: image, "contrast": enhance_contrast, "deskew": deskew}


class Prediction(BaseModel):
    image_id: str
    condition: str
    text: str
    latency_seconds: float
    cost_usd: float = 0.0  # 이 방식으로 한 장을 읽는 비용(옮겨 적은 것도 원래 값)
    input_sha256: str
    reused_from: str | None = None
    base: str | None = None  # 후처리(c)가 글을 가져온 조건
    error: str | None = None


class StoredOcr(OcrEngine):
    """이미 읽어 둔 글을 돌려준다. 후처리(c)가 A의 결과를 다시 읽지 않고 쓴다."""

    def __init__(self, prediction: Prediction) -> None:
        self._prediction = prediction
        self.name = prediction.condition

    def read(self, image: Image.Image) -> OcrOutput:
        stored = self._prediction
        return OcrOutput(text=stored.text, latency_seconds=stored.latency_seconds)


def prepare(image: Image.Image, condition: Condition) -> Image.Image:
    image = _PREPROCESS[condition.preprocess](image)
    return limit_long_edge(image, condition.max_edge) if condition.max_edge else image


def fingerprint(image: Image.Image) -> str:
    return hashlib.sha256(f"{image.size}".encode() + image.tobytes()).hexdigest()


def reusable_key(condition: str, image_id: str, sha: str) -> tuple[str, bool, str, str]:
    settings = CONDITIONS[condition]
    return settings.family, settings.use_cls, image_id, sha


def run_condition(
    condition: Condition,
    images: Sequence[tuple[str, Callable[[], Image.Image]]],
    engine_for: Callable[[str], OcrEngine],
    *,
    existing: Sequence[Prediction],
    reusable: Sequence[Prediction],
    save: Callable[[Prediction], None],
    spent: Callable[[], float] = lambda: 0.0,
    base: str | None = None,
) -> None:
    """`existing`(이 조건의 결과)에 없는 이미지만 읽는다. `spent`는 지금까지 쓴 비용."""
    done = {p.image_id for p in existing}
    known = {reusable_key(p.condition, p.image_id, p.input_sha256): p for p in reusable}
    for image_id, load in images:
        if image_id in done:
            continue
        image = prepare(load(), condition)
        sha = fingerprint(image)
        # 후처리의 입력은 이미지가 아니라 글이라 옮겨 적지 않는다
        same = None if condition.family == "c" else known.get(
            reusable_key(condition.name, image_id, sha)
        )  # fmt: skip
        if same is not None:
            update = {"condition": condition.name, "reused_from": same.condition}
            save(same.model_copy(update=update))
            continue
        save(_read(condition.name, image_id, image, sha, engine_for(image_id), spent, base))


def _read(
    condition: str,
    image_id: str,
    image: Image.Image,
    sha: str,
    engine: OcrEngine,
    spent: Callable[[], float],
    base: str | None,
) -> Prediction:
    before, start = spent(), time.perf_counter()
    text, error = "", None
    try:
        output = engine.read(image)
        text, latency = output.text, output.latency_seconds
    except (LLMTruncatedError, LLMRefusalError) as failure:
        error, latency = type(failure).__name__, time.perf_counter() - start
    return Prediction(
        image_id=image_id,
        condition=condition,
        text=text,
        latency_seconds=latency,
        cost_usd=spent() - before,
        input_sha256=sha,
        base=base,
        error=error,
    )
