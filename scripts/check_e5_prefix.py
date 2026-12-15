"""e5 접두어('query: ', 'passage: ')가 실제로 효과가 있는지 작은 표본으로 확인한다 (dev만).

마스터 키 5,000개 + dev 스트레스 정답 키를 색인하고, dev 스트레스 질의의 top-1 정확도를
접두어를 제대로 넣었을 때 / 아예 뺐을 때 / 질의·문서를 반대로 넣었을 때 비교한다.
"""

import random
from pathlib import Path

import numpy as np
from sentence_transformers import SentenceTransformer

from flipfact.config import EMBEDDING_MODELS, STRESS_DIR
from flipfact.eval.normalize_stress import cases_path, read_cases
from flipfact.normalize.keys import normalize_key
from flipfact.normalize.master import MasterTable

spec = EMBEDDING_MODELS["multilingual-e5-small"]
model = SentenceTransformer(spec["hf_name"], device="cpu")
master = MasterTable()
cases = [c for c in read_cases(cases_path(Path(STRESS_DIR), "dev")) if c.ingredient_id][:300]
rng = random.Random(1)
gold_keys = {normalize_key(c.base_text) for c in cases}
keys = list(master.by_key)
sample = set(rng.sample(keys, 5000)) | {k for k in gold_keys if k in master.by_key}
keys = sorted(sample)
texts = [master.key_text[k] for k in keys]
gold = [normalize_key(c.base_text) for c in cases]


def accuracy(doc_prefix: str, query_prefix: str) -> float:
    docs = model.encode([doc_prefix + t for t in texts], normalize_embeddings=True, batch_size=64)
    queries = model.encode(
        [query_prefix + c.text for c in cases], normalize_embeddings=True, batch_size=64
    )
    best = np.argmax(queries @ docs.T, axis=1)
    return float(np.mean([keys[b] == g for b, g in zip(best, gold, strict=True)]))


for name, dp, qp in [
    ("올바름 (passage/query)", "passage: ", "query: "),
    ("접두어 없음", "", ""),
    ("거꾸로 (query/passage)", "query: ", "passage: "),
]:
    print(f"{name:24} top-1 {accuracy(dp, qp):.3f}")
