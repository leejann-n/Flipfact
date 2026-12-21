"""앱이 시작할 때 데이터를 준비한다. 어떤 방식으로든 번들이 검증되지 않으면 시작하지 않는다."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from flipfact import config
from flipfact.clients.bundle_download import GitHubReleaseDownloader
from flipfact.deploy.install import BundleDownloader, BundleError, ensure_bundle
from flipfact.deploy.manifest import BundleManifest


def prepare_data(
    settings: config.Settings | None = None,
    manifest_path: Path = config.DEPLOY_BUNDLE_MANIFEST,
    target: Path = config.DEPLOY_BUNDLE_TARGET,
    *,
    downloader_factory: Callable[..., BundleDownloader] = GitHubReleaseDownloader,
) -> str:
    """`already`·`local`·`installed`·`skipped` 중 하나. 실패하면 `BundleError`.

    - 저장소(FLIPFACT_BUNDLE_REPO)가 있으면 Release에서 받아 검증한다. 토큰은 비공개일 때만 있다.
    - 없으면 로컬 데이터를 쓴다(개발). 매니페스트가 아직 없으면 검사를 건너뛴다(`skipped`).
    """
    settings = settings or config.get_settings()
    repo = settings.bundle_repo
    if not manifest_path.is_file():
        if repo:
            raise BundleError(f"번들 매니페스트({manifest_path})가 없어 데이터를 검증할 수 없다")
        return "skipped"
    manifest = BundleManifest.load(manifest_path)
    downloader = downloader_factory(repo, settings.bundle_token) if repo else None
    return ensure_bundle(manifest, target, downloader)
