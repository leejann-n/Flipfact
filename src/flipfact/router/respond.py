"""세 구조(규칙, supervisor, 단일 에이전트)가 같이 쓰는 응답 계층 (ADR-002).

구조마다 다른 것은 라우터 함수뿐이다. 의료 가드, 근거 조회, 회수 조회는 여기서 기존 코드를 부른다.
가드는 라우터와 상관없이 모든 응답에 붙는다. LLM은 답 문장을 쓰지 않는다.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date

from pydantic import BaseModel

from flipfact.agent.guardrails import check_medical, medical_notice
from flipfact.agent.models import DISCLAIMER
from flipfact.ingest.recalls import RecallRecord
from flipfact.recall.matcher import RecallResult, check_recall
from flipfact.router.intents import Intent
from flipfact.router.models import Route, RouteContext, Router
from flipfact.service.analysis import AnalysisService
from flipfact.service.qa import DialogState, QaAnswer, answer_question

ASK_PRODUCT = "조회할 제품 이름을 알려 주세요."
NO_RECALL_DATA = "회수·판매중지 데이터가 없어 조회할 수 없습니다."
GUIDES: dict[Intent, str] = {
    "analyze": "'직접 분석' 탭의 입력칸에 전성분을 붙여 넣어 주세요.",
    "compare": "'비교' 탭에 두 제품의 전성분을 각각 붙여 넣어 주세요.",
    "routine": "'내 화장대' 탭에 함께 쓰는 제품들의 전성분을 넣어 주세요.",
    "unsupported": (
        "이 서비스가 하지 않는 요청입니다. 성분표 분석·비교, 루틴 점검, 성분 질문, "
        "회수 이력 조회를 할 수 있습니다."
    ),
}


class Reply(BaseModel):
    intent: Intent
    message: str
    medical_notice: str | None = None
    qa: QaAnswer | None = None
    recall: RecallResult | None = None
    disclaimer: str = DISCLAIMER


def context_of(state: DialogState) -> RouteContext:
    analysis = state.analysis
    return RouteContext(
        ingredients=[t.text for t in analysis.tokens] if analysis else [],
        flagged=[t.text for t in analysis.flagged()] if analysis else [],
        focus=state.focus,
    )


class Assistant:
    def __init__(
        self,
        service: AnalysisService,
        recalls: Sequence[RecallRecord],
        *,
        snapshot: str,
        today: Callable[[], date] = date.today,
    ) -> None:
        self.service = service
        self._recalls = recalls
        self._snapshot = snapshot
        self._today = today

    def respond(self, router: Router, text: str, state: DialogState) -> Reply:
        text = self.service.check_text(text)
        notice = medical_notice(check_medical(text))
        route = router(text, context_of(state))
        reply = self._dispatch(route, text, state)
        return reply.model_copy(update={"medical_notice": notice})

    def _dispatch(self, route: Route, text: str, state: DialogState) -> Reply:
        if route.intent == "qa":
            answer = answer_question(self.service, text, state, mentioned=route.ingredients)
            return Reply(intent="qa", message=answer.message, qa=answer)
        if route.intent == "recall":
            return self._recall(route.product_name)
        return Reply(intent=route.intent, message=GUIDES[route.intent])

    def _recall(self, product_name: str) -> Reply:
        if not self._recalls:
            return Reply(intent="recall", message=NO_RECALL_DATA)
        if not product_name.strip():
            return Reply(intent="recall", message=ASK_PRODUCT)
        result = check_recall(
            product_name, self._recalls, snapshot=self._snapshot, today=self._today()
        )
        return Reply(intent="recall", message=result.message, recall=result)
