"""LangSmith로 나가는 HTTP를 가로채는 가짜 세션. 실제로는 아무것도 보내지 않는다."""

from __future__ import annotations

from typing import Any

import requests


class CaptureSession(requests.Session):
    def __init__(self) -> None:
        super().__init__()
        self.bodies: list[bytes] = []

    def request(self, method: str, url: str, *args: Any, **kwargs: Any):  # type: ignore[override]
        data = kwargs.get("data")
        if data is not None:
            body = data.read() if hasattr(data, "read") else data
            self.bodies.append(body.encode() if isinstance(body, str) else bytes(body))
        response = requests.Response()
        response.status_code = 200
        response._content = b"{}"
        response.url = url
        return response

    @property
    def sent(self) -> str:
        return b"".join(self.bodies).decode("utf-8", errors="replace")
