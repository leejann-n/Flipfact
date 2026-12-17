"""공개 웹 페이지 수집 클라이언트.

- robots.txt가 막는 URL은 요청하지 않고 `RobotsDisallowedError`를 낸다.
- 요청 사이에 간격을 둔다. 인증서 검증은 끄지 않고 시스템 인증서를 쓴다.
- 받은 본문을 해석하지 않고 그대로 돌려준다. (해석은 `ingest/products.py`)
"""

import ssl
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from flipfact.config import WEB_REQUEST_INTERVAL_SECONDS, WEB_TIMEOUT_SECONDS, WEB_USER_AGENT


class RobotsDisallowedError(Exception):
    """robots.txt가 이 URL의 수집을 허용하지 않는다."""


class WebPageClient:
    def __init__(
        self,
        *,
        interval_seconds: float = WEB_REQUEST_INTERVAL_SECONDS,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = http or httpx.Client(
            verify=ssl.create_default_context(),
            timeout=WEB_TIMEOUT_SECONDS,
            follow_redirects=True,
            headers={"User-Agent": WEB_USER_AGENT},
        )
        self._interval = interval_seconds
        self._sleep = sleep
        self._robots: dict[str, RobotFileParser] = {}
        self._requested = False

    def _robots_for(self, url: str) -> RobotFileParser:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            parser = RobotFileParser()
            response = self._http.get(f"{origin}/robots.txt")
            if response.status_code == 200:
                parser.parse(response.text.splitlines())
            else:  # robots.txt가 없으면 제한이 없다는 표준 해석
                parser.parse([])
            self._robots[origin] = parser
        return self._robots[origin]

    def _before_request(self, url: str) -> None:
        if not self._robots_for(url).can_fetch(WEB_USER_AGENT, url):
            raise RobotsDisallowedError(url)
        if self._requested:
            self._sleep(self._interval)
        self._requested = True

    def download(self, url: str, path: Path) -> None:
        """파일을 `path`에 받는다. 실패하면 반쪽 파일을 남기지 않는다."""
        self._before_request(url)
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".part")
        try:
            with self._http.stream("GET", url) as response:
                response.raise_for_status()
                with partial.open("wb") as handle:
                    for chunk in response.iter_bytes():
                        handle.write(chunk)
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)

    def get_text(self, url: str) -> str:
        self._before_request(url)
        response = self._http.get(url)
        response.raise_for_status()
        return response.text
