"""배포 번들을 만들고 매니페스트를 갱신한다. Release 업로드는 하지 않는다 (사용자 승인 뒤 수동).

uv run python scripts/build_deploy_bundle.py            # 번들 + data/manifests/deploy_bundle.json
uv run python scripts/build_deploy_bundle.py --dry-run  # 만들지 않고 무엇이 들어갈지만 본다
"""

import argparse
import subprocess
import sys
from pathlib import Path

from flipfact import config
from flipfact.deploy.build import BundleBuildError, build_bundle


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=True, encoding="utf-8"
    ).stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(config.DEPLOY_BUNDLE_OUT_DIR))
    parser.add_argument("--manifest", default=str(config.DEPLOY_BUNDLE_MANIFEST))
    parser.add_argument("--notice", default=str(config.DEPLOY_BUNDLE_NOTICE_SOURCE))
    args = parser.parse_args()
    commit = _git("rev-parse", "HEAD")
    dirty = bool(_git("status", "--porcelain", "--untracked-files=no"))
    try:
        manifest = build_bundle(
            config.DEPLOY_BUNDLE_TARGET,
            Path(args.out),
            model_name=config.EMBEDDING_MODEL,
            commit=commit,
            dirty=dirty,
            notice=Path(args.notice),
        )
    except BundleBuildError as error:
        print(f"번들을 만들지 못했다: {error}", file=sys.stderr)
        return 1
    manifest.save(Path(args.manifest))
    print(f"{args.out}/{manifest.asset}  {manifest.size:,} bytes  sha256 {manifest.sha256}")
    print(f"태그 {manifest.tag} · 기준일 {manifest.data.snapshot} · 파일 {len(manifest.files)}개")
    print(f"매니페스트 {args.manifest} (만든 커밋 {commit[:7]}{', 변경 있음' if dirty else ''})")
    print("Release 업로드는 하지 않았다. 사용자 승인 뒤 gh release로 올린다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
