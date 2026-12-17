"""LLM을 쓰는 OCR 후보: 비전 LLM이 바로 읽기, 로컬 OCR 글을 LLM이 고치기."""

import time

from PIL import Image

from flipfact import config
from flipfact.clients.llm import LLMClient, LLMMessage
from flipfact.clients.vision_llm import VisionClient
from flipfact.ocr.base import OcrEngine, OcrOutput
from flipfact.ocr.preprocess import limit_long_edge, to_jpeg_bytes


class VisionOcrEngine(OcrEngine):
    def __init__(
        self,
        client: VisionClient,
        prompt: str,
        *,
        max_edge: int | None = config.OCR_VISION_MAX_EDGE_PX,  # None이면 원본 크기로 보낸다
    ) -> None:
        self._max_edge = max_edge
        self._client = client
        self._prompt = prompt
        self.name = f"vision:{client.model}"

    def read(self, image: Image.Image) -> OcrOutput:
        small = limit_long_edge(image, self._max_edge) if self._max_edge else image
        data = to_jpeg_bytes(small, quality=config.OCR_JPEG_QUALITY)
        start = time.perf_counter()
        text = self._client.read_text(data, self._prompt)
        elapsed = time.perf_counter() - start
        usage = (self._client.last_usage,) if self._client.last_usage else ()
        return OcrOutput(text=text, latency_seconds=elapsed, usage=usage)


class PostprocessOcrEngine(OcrEngine):
    """`base`가 읽은 글만 LLM에 보낸다(이미지는 보내지 않는다)."""

    def __init__(self, base: OcrEngine, llm: LLMClient, prompt: str) -> None:
        self._base = base
        self._llm = llm
        self._prompt = prompt
        self.name = f"{base.name}+{llm.model}"

    def read(self, image: Image.Image) -> OcrOutput:
        first = self._base.read(image)
        if not first.text.strip():
            return first
        messages = [
            LLMMessage(role="system", content=self._prompt),
            LLMMessage(role="user", content=first.text),
        ]
        start = time.perf_counter()
        text = self._llm.complete(messages)
        elapsed = time.perf_counter() - start
        usage = (*first.usage, self._llm.last_usage) if self._llm.last_usage else first.usage
        return OcrOutput(text=text, latency_seconds=first.latency_seconds + elapsed, usage=usage)
