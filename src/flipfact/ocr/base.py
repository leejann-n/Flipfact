"""OCR 방식의 공통 인터페이스. 실제 호출 구현은 `clients/`에만 둔다."""

from abc import ABC, abstractmethod

from PIL import Image
from pydantic import BaseModel

from flipfact.clients.llm import LLMUsage


class OcrOutput(BaseModel):
    """이미지 한 장을 읽은 결과. 비용은 `usage`에 단가를 곱해 계산한다."""

    text: str
    latency_seconds: float
    usage: tuple[LLMUsage, ...] = ()  # 로컬 OCR은 비어 있다


class OcrEngine(ABC):
    name: str

    @abstractmethod
    def read(self, image: Image.Image) -> OcrOutput:
        """`preprocess.load_image`로 연 이미지를 읽는다."""
