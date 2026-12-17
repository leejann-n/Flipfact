"""웹 클라이언트의 파일 내려받기. 실제 요청 없이 가짜 전송 계층으로 확인한다."""

from pathlib import Path

import httpx
import pytest

from flipfact.clients.web_pages import RobotsDisallowedError, WebPageClient

ROBOTS = "User-agent: *\nDisallow: /api\n"


def _client(handler, sleeps: list[float] | None = None) -> WebPageClient:
    return WebPageClient(
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        interval_seconds=1.0,
        sleep=(sleeps if sleeps is not None else []).append,
    )


def _handler(requested: list[str], status: int = 200):
    def handle(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=ROBOTS)
        return httpx.Response(status, content=b"\x1f\x8b-bytes")

    return handle


def test_download_writes_the_bytes_and_creates_parent_folders(tmp_path: Path) -> None:
    target = tmp_path / "a" / "export.gz"

    _client(_handler([])).download("https://example.org/data/export.gz", target)

    assert target.read_bytes() == b"\x1f\x8b-bytes"


def test_download_refuses_a_url_that_robots_disallows(tmp_path: Path) -> None:
    requested: list[str] = []

    with pytest.raises(RobotsDisallowedError):
        _client(_handler(requested)).download("https://example.org/api/x", tmp_path / "x")

    assert requested == ["/robots.txt"]
    assert not (tmp_path / "x").exists()


def test_failed_download_leaves_no_file(tmp_path: Path) -> None:
    with pytest.raises(httpx.HTTPStatusError):
        _client(_handler([], status=404)).download("https://example.org/data/x", tmp_path / "x")

    assert list(tmp_path.iterdir()) == []


def test_download_waits_between_requests(tmp_path: Path) -> None:
    sleeps: list[float] = []
    client = _client(_handler([]), sleeps)

    client.download("https://example.org/data/1", tmp_path / "1")
    client.download("https://example.org/data/2", tmp_path / "2")

    assert sleeps == [1.0]
