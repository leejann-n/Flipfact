"""로컬 오픈소스 OCR(RapidOCR, PaddleOCR 모델의 ONNX 실행). 이미지는 밖으로 나가지 않는다.

인식 모델은 처음 만들 때 내려받고 라이브러리가 sha256을 확인한다.
"""

import time
from collections.abc import Callable
from typing import Any

from PIL import Image

from flipfact import config
from flipfact.ocr.base import OcrEngine, OcrOutput


def _build_engine(lang: str, use_cls: bool) -> Callable[[Image.Image], Any]:
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    return RapidOCR(
        params={
            "Global.log_level": "error",
            "Global.use_cls": use_cls,
            "Rec.lang_type": LangRec(lang),
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.model_type": ModelType.MOBILE,
        }
    )


class RapidOcrEngine(OcrEngine):
    name = "rapidocr"

    def __init__(
        self,
        *,
        engine: Callable[[Image.Image], Any] | None = None,
        lang: str = config.OCR_RAPIDOCR_LANG,
        use_cls: bool | None = None,
    ) -> None:
        use_cls = config.OCR_RAPIDOCR_USE_CLS if use_cls is None else use_cls
        self._engine = engine or _build_engine(lang, use_cls)

    def read(self, image: Image.Image) -> OcrOutput:
        start = time.perf_counter()
        result = self._engine(image)
        elapsed = time.perf_counter() - start
        return OcrOutput(text="\n".join(result.txts or ()), latency_seconds=elapsed)

    def lines(self, image: Image.Image) -> list[tuple[tuple[int, int, int, int], str]]:
        """줄마다 (왼쪽, 위, 오른쪽, 아래) 상자와 글. 사람에게 위치를 보여줄 때 쓴다."""
        result = self._engine(image)
        lines = []
        for quad, text in zip(result.boxes if result.txts else (), result.txts or (), strict=True):
            xs, ys = [p[0] for p in quad], [p[1] for p in quad]
            box = (round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys)))
            lines.append((box, text))
        return lines
