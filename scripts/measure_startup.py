"""배포 번들의 설치·시작 시간, 최대 메모리, 결정적 요청 지연을 잰다 (Phase 07 U6d).

실제 `data/processed`는 건드리지 않는다. 번들을 임시 폴더에 설치해서 그 데이터로 앱 부품을 조립한다.
모델 가중치는 임시 HF_HOME에 받는다(첫 실행 = 콜드, 두 번째 = 웜). 실제 API 호출은 없다
(요청은 모두 `mode="deterministic"`, 키도 넘기지 않는다).

    uv run python scripts/measure_startup.py --scratch <빈 폴더>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUESTS = 30


def _peak_mb() -> float:
    import psutil

    info = psutil.Process().memory_info()
    peak = getattr(info, "peak_wset", None) or info.rss  # Windows는 최대값, 그 밖에는 현재 RSS
    return round(peak / 1024 / 1024, 1)


def child(target: Path) -> None:
    from flipfact import config

    config.DB_PATH = target / "flipfact.sqlite"
    config.CHROMA_DIR = target / "chroma"
    config.EMBEDDING_CACHE_DIR = target / "embeddings"
    config.DEPLOY_BUNDLE_TARGET = target
    config.DEMO_DIR = ROOT / config.DEMO_DIR
    config.KNOWLEDGE_DIR = ROOT / config.KNOWLEDGE_DIR
    os.environ.pop("ANTHROPIC_API_KEY", None)  # 키가 있어도 쓰지 않는다
    t0 = time.perf_counter()
    from flipfact.api.runtime import build_runtime
    from flipfact.service.models import AnalysisRequest

    t_import = time.perf_counter() - t0
    after_import = _peak_mb()
    t0 = time.perf_counter()
    runtime = build_runtime()
    t_build = time.perf_counter() - t0
    after_build = _peak_mb()
    specs = json.loads((ROOT / "data/demo/specs.json").read_text(encoding="utf-8"))
    latencies = []
    for i in range(REQUESTS):
        request = AnalysisRequest(text=specs[i % len(specs)]["text"], mode="deterministic")
        t0 = time.perf_counter()
        runtime.analysis.run(request, None)
        latencies.append(time.perf_counter() - t0)
    latencies.sort()
    print(
        "RESULT "
        + json.dumps(
            {
                "import_s": round(t_import, 1),
                "build_runtime_s": round(t_build, 1),
                "peak_mb_after_import": after_import,
                "peak_mb_after_build": after_build,
                "peak_mb_after_requests": _peak_mb(),
                "request_p50_s": round(statistics.median(latencies), 3),
                "request_p95_s": round(latencies[int(len(latencies) * 0.95) - 1], 3),
                "requests": REQUESTS,
            }
        )
    )


class _CopyDownloader:
    def __init__(self, archive: Path) -> None:
        self.archive = archive

    def download(self, manifest, dest: Path) -> None:  # type: ignore[no-untyped-def]
        shutil.copyfile(self.archive, dest)


def parent(scratch: Path) -> None:
    from flipfact import config
    from flipfact.deploy.install import ensure_bundle
    from flipfact.deploy.manifest import BundleManifest

    manifest = BundleManifest.load(ROOT / config.DEPLOY_BUNDLE_MANIFEST)
    archive = ROOT / config.DEPLOY_BUNDLE_OUT_DIR / manifest.asset
    target = scratch / "target"
    shutil.rmtree(target, ignore_errors=True)
    t0 = time.perf_counter()
    state = ensure_bundle(manifest, target, _CopyDownloader(archive))
    print(f"번들 검증+설치({state}): {time.perf_counter() - t0:.1f}s ({manifest.size / 1e6:.1f}MB)")
    hf_home = scratch / "hf_home"
    shutil.rmtree(hf_home, ignore_errors=True)
    for name in ("cold", "warm"):
        env = {**os.environ, "HF_HOME": str(hf_home), "PYTHONUTF8": "1"}
        t0 = time.perf_counter()
        out = subprocess.run(
            [sys.executable, __file__, "--child", "--target", str(target)],
            capture_output=True, text=True, encoding="utf-8", env=env, cwd=ROOT,
        )  # fmt: skip
        wall = time.perf_counter() - t0
        line = next((x for x in out.stdout.splitlines() if x.startswith("RESULT ")), None)
        if line is None:
            print(f"[{name}] 실패\n{out.stderr[-1500:]}")
            return
        print(f"[{name}] 프로세스 전체 {wall:.1f}s  {line[7:]}")
    size = sum(p.stat().st_size for p in hf_home.rglob("*") if p.is_file())
    print(f"HF 캐시 크기: {size / 1e6:.0f}MB")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--child", action="store_true")
    parser.add_argument("--target", type=Path)
    args = parser.parse_args()
    if args.child:
        child(args.target)
    else:
        parent(args.scratch)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
