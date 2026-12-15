"""로컬 다국어 문장 임베딩 클라이언트. 외부 라이브러리(sentence-transformers) 호출은 여기에만 둔다.

테스트에서는 `FakeEmbeddingClient`를 쓰고 실제 모델을 부르지 않는다.
모델 파일을 처음 받을 때의 HTTPS 검증은 **끄지 않고** OS 인증서 저장소(truststore)를 쓴다.
생성형 LLM이 아니라 "문자열 → 벡터" 변환만 한다.
"""

import hashlib
from typing import Literal, Protocol

import numpy as np

from flipfact.config import EMBEDDING_BATCH_SIZE, EMBEDDING_MODELS

Kind = Literal["query", "passage"]


class EmbeddingClient(Protocol):
    model_name: str

    def encode(self, texts: list[str], kind: Kind) -> np.ndarray:
        """(len(texts), dim) float32, 행마다 길이 1로 정규화(코사인 = 내적)."""
        ...


class SentenceTransformerClient:
    def __init__(self, model_name: str, device: str = "cpu") -> None:
        if model_name not in EMBEDDING_MODELS:
            raise ValueError(f"모르는 임베딩 모델: {model_name}")
        import truststore  # 인증서 검증을 끄지 않고 OS 저장소를 쓴다

        truststore.inject_into_ssl()
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self.spec = EMBEDDING_MODELS[model_name]
        self.model = SentenceTransformer(self.spec["hf_name"], device=device)

    def encode(self, texts: list[str], kind: Kind) -> np.ndarray:
        prefix = self.spec[f"{kind}_prefix"]
        vectors = self.model.encode(
            [prefix + t for t in texts],
            batch_size=EMBEDDING_BATCH_SIZE,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)


class FakeEmbeddingClient:
    """테스트용: 글자 2-gram 해시를 벡터로 쓴다. 비슷한 글자열은 비슷한 벡터가 된다."""

    model_name = "fake"

    def __init__(self, dim: int = 256) -> None:
        self.dim = dim

    def encode(self, texts: list[str], kind: Kind) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            t = text.lower()
            for gram in {t[i : i + 2] for i in range(max(1, len(t) - 1))}:
                out[row, int(hashlib.md5(gram.encode()).hexdigest(), 16) % self.dim] += 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1, norms)
