"""UI가 API를 HTTP로 부를 때 쓰는 런타임. 화면이 아는 동작(분석, 남은 횟수)만 같은 모양으로 맞춘다.

직접 모드의 `Runtime`(서비스를 바로 부름)과 이 `RemoteRuntime`(HTTP로 부름)은 화면 입장에서 같다.
화면 코드는 한 벌이고, 두 구현이 같은 결과를 내는지는 테스트가 비교한다.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from flipfact.api.schemas import UsageOut
from flipfact.clients.flipfact_api import FlipFactApiClient
from flipfact.personalize.wardrobe import Wardrobe
from flipfact.service.ask import AskResult
from flipfact.service.compare import CompareResult
from flipfact.service.ingredients import DataInfo
from flipfact.service.models import AnalysisRequest, Profile, ProgressEvent, ResultEvent
from flipfact.service.recall import RecallView
from flipfact.service.wardrobe import WardrobeReport


class RemoteAnalysis:
    def __init__(self, client: FlipFactApiClient) -> None:
        self._client = client

    def stream(
        self, request: AnalysisRequest, session_id: str | None
    ) -> Iterator[ProgressEvent | ResultEvent]:
        return self._client.stream(request, session_id)

    def run(self, request: AnalysisRequest, session_id: str | None) -> ResultEvent:
        result = None
        for event in self.stream(request, session_id):
            if isinstance(event, ResultEvent):
                result = event
        assert result is not None
        return result


class RemoteWardrobe:
    def __init__(self, client: FlipFactApiClient) -> None:
        self._client = client

    def check(self, wardrobe: Wardrobe) -> WardrobeReport:
        return self._client.check_wardrobe(wardrobe)


class RemoteAsk:
    def __init__(self, client: FlipFactApiClient) -> None:
        self._client = client

    def ask(self, question, *, label_text=None, focus=(), session_id) -> AskResult:  # type: ignore[no-untyped-def]
        return self._client.ask(question, label_text, list(focus), session_id)


class RemoteCompare:
    def __init__(self, client: FlipFactApiClient) -> None:
        self._client = client

    def compare(self, text_a: str, text_b: str, profile: Profile | None = None) -> CompareResult:
        return self._client.compare(text_a, text_b, profile or Profile())


class RemoteRecalls:
    def __init__(self, client: FlipFactApiClient) -> None:
        self._client = client

    def lookup(self, product_name: str) -> RecallView:
        return self._client.recalls(product_name)


class RemoteUsage:
    def __init__(self, client: FlipFactApiClient) -> None:
        self._client = client

    def usage(self, session_id: str | None) -> UsageOut:
        return self._client.usage(session_id)


@dataclass
class RemoteRuntime:
    analysis: RemoteAnalysis
    limiter: RemoteUsage
    data_info: DataInfo | None
    llm_enabled: bool
    photo_enabled: bool
    wardrobe: RemoteWardrobe | None = None
    ask: RemoteAsk | None = None
    compare: RemoteCompare | None = None
    recalls: RemoteRecalls | None = None


def build_remote_runtime(client: FlipFactApiClient) -> RemoteRuntime:
    """서버의 `/health`로 기능 여부와 데이터 기준일을 읽는다. 서버가 없으면 예외로 시작을 막는다."""
    health = client.health()
    return RemoteRuntime(
        analysis=RemoteAnalysis(client),
        limiter=RemoteUsage(client),
        data_info=health.data,
        llm_enabled=health.llm_enabled,
        photo_enabled=health.photo_enabled,
        wardrobe=RemoteWardrobe(client) if health.wardrobe_enabled else None,
        ask=RemoteAsk(client) if health.ask_enabled else None,
        compare=RemoteCompare(client) if health.compare_enabled else None,
        recalls=RemoteRecalls(client) if health.recall_enabled else None,
    )
