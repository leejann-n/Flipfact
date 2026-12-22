"""시작할 때 데이터 준비: 설정에 따라 로컬 데이터를 쓰거나 번들을 받아 검증한다."""

from pathlib import Path

import pytest

from deploy_fixtures import MODEL, make_notice, make_source
from flipfact import config
from flipfact.deploy.build import build_bundle
from flipfact.deploy.install import BundleError
from flipfact.deploy.startup import prepare_data


def _settings(**env: str) -> config.Settings:
    return config.Settings(_env_file=None, **env)  # type: ignore[call-arg, arg-type]


def _bundle(tmp_path: Path):  # type: ignore[no-untyped-def]
    source = make_source(tmp_path / "src")
    manifest = build_bundle(
        source,
        tmp_path / "out",
        model_name=MODEL,
        commit="c",
        dirty=False,
        notice=make_notice(tmp_path / "notice"),
    )
    manifest_path = tmp_path / "deploy_bundle.json"
    manifest.save(manifest_path)
    return source, manifest, manifest_path, tmp_path / "out" / manifest.asset


def test_without_a_repo_the_local_data_is_used(tmp_path: Path) -> None:
    source, _, manifest_path, _ = _bundle(tmp_path)

    assert prepare_data(_settings(), manifest_path, source) == "local"


def test_without_a_repo_and_without_data_the_start_is_refused(tmp_path: Path) -> None:
    _, _, manifest_path, _ = _bundle(tmp_path)

    with pytest.raises(BundleError):
        prepare_data(_settings(), manifest_path, tmp_path / "empty")


def test_with_a_repo_the_bundle_is_downloaded_and_installed(tmp_path: Path) -> None:
    _, manifest, manifest_path, archive = _bundle(tmp_path)
    made: list[tuple[str, str | None]] = []

    class Fake:
        def __init__(self, repo: str, token: object) -> None:
            secret = getattr(token, "get_secret_value", lambda: token)()
            made.append((repo, secret))

        def download(self, m, dest: Path) -> None:  # type: ignore[no-untyped-def]
            dest.write_bytes(archive.read_bytes())

    target = tmp_path / "target"
    settings = _settings(FLIPFACT_BUNDLE_REPO="owner/repo", FLIPFACT_BUNDLE_TOKEN="tok")

    assert prepare_data(settings, manifest_path, target, downloader_factory=Fake) == "installed"
    assert made == [("owner/repo", "tok")]
    assert (target / "flipfact.sqlite").exists()


def test_a_public_repo_gets_no_token(tmp_path: Path) -> None:
    _, _, manifest_path, archive = _bundle(tmp_path)
    made: list[object] = []

    class Fake:
        def __init__(self, repo: str, token: object) -> None:
            made.append(token)

        def download(self, m, dest: Path) -> None:  # type: ignore[no-untyped-def]
            dest.write_bytes(archive.read_bytes())

    prepare_data(
        _settings(FLIPFACT_BUNDLE_REPO="owner/repo"),
        manifest_path,
        tmp_path / "target",
        downloader_factory=Fake,
    )

    assert made == [None]


def test_a_repo_without_a_manifest_stops_the_start(tmp_path: Path) -> None:
    with pytest.raises(BundleError, match="매니페스트"):
        prepare_data(
            _settings(FLIPFACT_BUNDLE_REPO="owner/repo"), tmp_path / "none.json", tmp_path / "t"
        )
