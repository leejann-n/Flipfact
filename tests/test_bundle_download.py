"""번들 내려받기 (공개·비공개 겸용). 네트워크 없이 httpx.MockTransport로 응답을 만든다."""

from pathlib import Path

import httpx
import pytest

from flipfact.clients.bundle_download import GitHubReleaseDownloader
from flipfact.deploy.install import BundleError
from flipfact.deploy.manifest import BundleData, BundleManifest

SECRET = "ghp_SECRET_TOKEN_VALUE_123"
PAYLOAD = b"bundle-bytes" * 10


def _manifest(size: int = len(PAYLOAD)) -> BundleManifest:
    return BundleManifest(
        tag="data-20261215",
        asset="flipfact-data-20261215.tar.gz",
        sha256="0" * 64,
        size=size,
        data=BundleData(snapshot="20261215", effective_date="2026-03-18", notice_no="n"),
        embedding_model="m",
        built_from_commit="c",
        built_from_dirty=False,
        files=[],
    )


def _downloader(handler, token: str | None = None, repo: str = "owner/repo"):  # type: ignore[no-untyped-def]
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return GitHubReleaseDownloader(repo, token, client=client)


def test_public_repo_downloads_without_any_credentials(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"Location": "https://release-assets.example.com/x"})
        return httpx.Response(200, content=PAYLOAD)

    dest = tmp_path / "b.tar.gz"
    _downloader(handler).download(_manifest(), dest)

    assert dest.read_bytes() == PAYLOAD
    assert str(seen[0].url) == (
        "https://github.com/owner/repo/releases/download/data-20261215/flipfact-data-20261215.tar.gz"
    )
    assert all("authorization" not in r.headers for r in seen)


def test_private_repo_looks_up_the_asset_and_never_sends_the_token_to_the_redirect_host(
    tmp_path: Path,
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/releases/tags/data-20261215"):
            return httpx.Response(
                200,
                json={
                    "assets": [
                        {"id": 42, "name": "flipfact-data-20261215.tar.gz", "size": len(PAYLOAD)}
                    ]
                },
            )
        if request.url.path.endswith("/releases/assets/42"):
            return httpx.Response(
                302, headers={"Location": "https://objects.example.com/signed?sig=1"}
            )
        return httpx.Response(200, content=PAYLOAD)

    dest = tmp_path / "b.tar.gz"
    _downloader(handler, SECRET).download(_manifest(), dest)

    assert dest.read_bytes() == PAYLOAD
    lookup, asset, signed = seen
    assert lookup.headers["authorization"] == f"Bearer {SECRET}"
    assert lookup.headers["accept"] == "application/vnd.github+json"
    assert asset.headers["authorization"] == f"Bearer {SECRET}"
    assert asset.headers["accept"] == "application/octet-stream"
    assert (
        "authorization" not in signed.headers
    )  # 서명된 주소(다른 호스트)에는 토큰을 보내지 않는다


def test_private_repo_accepts_a_direct_200_from_the_asset_endpoint(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/releases/tags/data-20261215"):
            return httpx.Response(
                200,
                json={"assets": [{"id": 7, "name": "flipfact-data-20261215.tar.gz", "size": 1}]},
            )
        return httpx.Response(200, content=PAYLOAD)

    dest = tmp_path / "b.tar.gz"
    _downloader(handler, SECRET).download(_manifest(), dest)

    assert dest.read_bytes() == PAYLOAD


def test_an_asset_missing_from_the_release_is_reported_by_name(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"assets": [{"id": 1, "name": "other.tar.gz", "size": 1}]})

    with pytest.raises(BundleError, match="flipfact-data-20261215.tar.gz"):
        _downloader(handler, SECRET).download(_manifest(), tmp_path / "b")


def test_404_without_a_token_hints_that_a_private_repo_needs_one(tmp_path: Path) -> None:
    with pytest.raises(BundleError, match="비공개") as info:
        _downloader(lambda r: httpx.Response(404)).download(_manifest(), tmp_path / "b")

    assert "404" in str(info.value)


def test_error_messages_never_contain_the_token(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": f"Bad credentials {SECRET}"})

    with pytest.raises(BundleError) as info:
        _downloader(handler, SECRET).download(_manifest(), tmp_path / "b")

    assert SECRET not in str(info.value) and "401" in str(info.value)


def test_a_body_larger_than_the_manifest_is_aborted(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=PAYLOAD * 10)

    with pytest.raises(BundleError, match="크기"):
        _downloader(handler).download(_manifest(), tmp_path / "b")


def test_a_redirect_to_plain_http_is_refused(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://insecure.example.com/x"})

    with pytest.raises(BundleError, match="https"):
        _downloader(handler).download(_manifest(), tmp_path / "b")


def test_endless_redirects_are_cut_off(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://a.example.com/again"})

    with pytest.raises(BundleError, match="리다이렉트"):
        _downloader(handler).download(_manifest(), tmp_path / "b")


def test_network_failures_become_bundle_errors_without_the_token(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"boom {SECRET}")

    with pytest.raises(BundleError) as info:
        _downloader(handler, SECRET).download(_manifest(), tmp_path / "b")

    assert SECRET not in str(info.value) and "ConnectError" in str(info.value)


@pytest.mark.parametrize(
    "repo", ["a/b/c", "a b/c", "https://x/y", "../x", "owner", "o/r?x=1", "./x", "o/..", "o/."]
)
def test_a_malformed_repo_is_rejected_before_any_url_is_built(repo: str) -> None:
    with pytest.raises(ValueError):
        GitHubReleaseDownloader(repo, None)
