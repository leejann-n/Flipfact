"""GitHub Release에서 데이터 번들을 내려받는다 (ADR-035). 공개·비공개 저장소 겸용.

- 토큰이 없으면(공개 저장소) 공개 주소로 받는다. 인증 헤더를 보내지 않는다.
- 토큰이 있으면(비공개 저장소) 태그로 릴리스를 찾아 파일 id를 얻고, 파일 API에서
  `Accept: application/octet-stream`으로 받는다. 응답은 200이거나 다른 호스트로 가는 302다.
- 리다이렉트는 직접 따라간다. **다른 호스트(서명된 주소)에는 토큰을 보내지 않고**, https만 허용한다.
- 오류 메시지에 토큰을 싣지 않는다. 받은 내용의 검증(sha256)은 설치 단계가 한다.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote

import httpx
from pydantic import SecretStr

from flipfact import config
from flipfact.deploy.install import BundleError
from flipfact.deploy.manifest import BundleManifest

_USER_AGENT = "flipfact-bundle/1"
_MAX_REDIRECTS = 3
_CHUNK = 1024 * 1024
_API = "https://api.github.com"


class GitHubReleaseDownloader:
    def __init__(
        self,
        repo: str,
        token: str | SecretStr | None = None,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        if not re.fullmatch(config.DEPLOY_BUNDLE_REPO_PATTERN, repo):
            raise ValueError("번들 저장소는 owner/repo 형식이어야 한다")
        self._repo = repo
        secret = token.get_secret_value() if isinstance(token, SecretStr) else token
        self._token = secret or None
        self._client = client or httpx.Client(timeout=config.DEPLOY_BUNDLE_TIMEOUT_SECONDS)

    def download(self, manifest: BundleManifest, dest: Path) -> None:
        try:
            if self._token is None:
                url = (
                    f"https://github.com/{self._repo}/releases/download/"
                    f"{quote(manifest.tag)}/{quote(manifest.asset)}"
                )
                self._fetch(url, {}, manifest, dest)
            else:
                asset_id = self._find_asset_id(manifest)
                url = f"{_API}/repos/{self._repo}/releases/assets/{asset_id}"
                headers = {"Accept": "application/octet-stream", **self._auth()}
                self._fetch(url, headers, manifest, dest)
        except httpx.HTTPError as error:
            # 예외 문자열에는 요청 정보가 들어갈 수 있어 종류만 적는다
            raise BundleError(f"번들을 내려받지 못했다 ({type(error).__name__})") from None

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def _find_asset_id(self, manifest: BundleManifest) -> int:
        url = f"{_API}/repos/{self._repo}/releases/tags/{quote(manifest.tag)}"
        response = self._client.get(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": _USER_AGENT,
                **self._auth(),
            },
        )
        self._raise_for_status(response.status_code, "릴리스 조회")
        for asset in response.json().get("assets", []):
            if asset.get("name") == manifest.asset:
                return int(asset["id"])
        raise BundleError(f"릴리스 {manifest.tag}에 파일 {manifest.asset}이 없다")

    def _fetch(
        self, url: str, headers: dict[str, str], manifest: BundleManifest, dest: Path
    ) -> None:
        headers = {"User-Agent": _USER_AGENT, **headers}
        for _ in range(_MAX_REDIRECTS + 1):
            with self._client.stream("GET", url, headers=headers) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    url = self._redirect_target(response)
                    headers = {"User-Agent": _USER_AGENT}  # 다른 호스트로 인증 정보를 넘기지 않는다
                    continue
                self._raise_for_status(response.status_code, "내려받기")
                self._write(response, manifest, dest)
                return
        raise BundleError("리다이렉트가 너무 많다")

    @staticmethod
    def _redirect_target(response: httpx.Response) -> str:
        location = response.headers.get("location", "")
        if not location.startswith("https://"):
            raise BundleError("리다이렉트 주소가 https가 아니어서 따라가지 않는다")
        return location

    def _raise_for_status(self, status: int, what: str) -> None:
        if status == 200:
            return
        hint = ""
        if status in (401, 403, 404):
            hint = (
                " 토큰이 없다면 저장소가 비공개인지 확인한다."
                if self._token is None
                else " 토큰 권한과 저장소 이름, 태그를 확인한다."
            )
        raise BundleError(f"{what} 실패: HTTP {status}.{hint}")

    @staticmethod
    def _write(response: httpx.Response, manifest: BundleManifest, dest: Path) -> None:
        written = 0
        with dest.open("wb") as out:
            for chunk in response.iter_bytes(_CHUNK):
                written += len(chunk)
                if written > manifest.size:
                    raise BundleError(
                        f"받은 크기가 매니페스트({manifest.size:,}B)보다 커서 중단했다"
                    )
                out.write(chunk)
