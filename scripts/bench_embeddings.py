"""임베딩 모델 후보의 크기·메모리·검색 지연을 잰다 (ADR-010, 배포 제약 비교용).

사용법: `bench_embeddings.py <모델이름>` (모델마다 새 프로세스로 돌려야 메모리가 깨끗하게 잰다)
- 가중치 파일 크기: 실제로 읽는 가중치 파일(safetensors 우선)의 디스크 크기
- 메모리: 모델을 불러오고 색인 행렬을 읽은 뒤의 프로세스 RSS 증가분
- 검색 지연: 성분 1개(질의 1건)당 인코딩 + 4만 6천 키와의 유사도 계산 시간의 중앙값 (워밍업 후)
"""

import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np
import psutil

from flipfact.clients.embedding import SentenceTransformerClient
from flipfact.config import EMBEDDING_CACHE_DIR, EMBEDDING_MODELS
from flipfact.normalize.embedding import EmbeddingMatcher
from flipfact.normalize.master import MasterTable

QUERIES = [
    "나이아신아마이이드",
    "Hydrolyzed Acerola Fruit",
    "소듐하이알루로네이트",
    "Prunus Davidiana Flower Extract",
    "글리세닌",
] * 10


def weight_file_gb(hf_name: str) -> float:
    root = (
        Path.home()
        / ".cache"
        / "huggingface"
        / "hub"
        / f"models--{hf_name.replace('/', '--')}"
        / "snapshots"
    )
    sizes = {}
    for pattern in ("model.safetensors", "pytorch_model.bin"):
        for path in root.glob(f"*/{pattern}"):
            sizes.setdefault(pattern, path.stat().st_size)
    best = sizes.get("model.safetensors") or sizes.get("pytorch_model.bin") or 0
    return best / 1024**3


def main(name: str) -> None:
    proc = psutil.Process()
    before = proc.memory_info().rss
    master = MasterTable()
    client = SentenceTransformerClient(name)
    matcher = EmbeddingMatcher(master, client, threshold=0.0, cache_dir=EMBEDDING_CACHE_DIR)
    after = proc.memory_info().rss
    for q in QUERIES[:5]:
        matcher.top([q])  # 워밍업
    times = []
    for q in QUERIES:
        start = time.perf_counter()
        matcher.top([q])
        times.append((time.perf_counter() - start) * 1000)
    print(
        json.dumps(
            {
                "model": name,
                "weights_gb": round(weight_file_gb(EMBEDDING_MODELS[name]["hf_name"]), 2),
                "index_matrix_mb": round(matcher.matrix.nbytes / 1024**2, 1),
                "dim": int(matcher.matrix.shape[1]),
                "rss_after_mb": round(after / 1024**2),
                "rss_increase_mb": round((after - before) / 1024**2),
                "latency_ms_median": round(statistics.median(times), 1),
                "latency_ms_p95": round(float(np.percentile(times, 95)), 1),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main(sys.argv[1])
