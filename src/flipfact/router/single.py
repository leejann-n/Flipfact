"""(B) 단일 에이전트 + 도구 호출 (ADR-002).

한 번 호출해 처음 고른 도구를 경로로 삼는다. 도구는 코드가 실행하고
결과를 모델에게 다시 주지 않는다.
"""

from typing import Any

from flipfact.agent.prompts import load_prompt
from flipfact.clients.llm import LLMClient, LLMMessage, ToolSpec
from flipfact.router.intents import DESCRIPTIONS, Intent
from flipfact.router.models import Route, RouteContext, Router
from flipfact.router.prompting import for_node, user_message

SINGLE_PROMPT = "router_single_v2"
TOOL_INTENTS: dict[str, Intent] = {
    "analyze_label": "analyze",
    "compare_labels": "compare",
    "check_recall": "recall",
    "check_routine": "routine",
    "answer_question": "qa",
}
_ARGUMENTS: dict[str, dict[str, Any]] = {
    "check_recall": {
        "product_name": {
            "type": "string",
            "description": "발화에 적힌 제품 이름 그대로. 없으면 빈 문자열",
        }
    },
    "answer_question": {
        "ingredients": {
            "type": "array",
            "items": {"type": "string"},
            "description": "질문이 가리키는 성분 이름. 가리키는 말이면 직전 분석에서 고른다. "
            "알 수 없으면 빈 목록",
        }
    },
}


def _tool(name: str, intent: Intent) -> ToolSpec:
    properties = _ARGUMENTS.get(name, {})
    return ToolSpec(
        name=name,
        description=DESCRIPTIONS[intent],
        parameters={
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    )


TOOLS = [_tool(name, intent) for name, intent in TOOL_INTENTS.items()]


def build_single_agent(llm: LLMClient) -> Router:
    def route(text: str, context: RouteContext) -> Route:
        messages = [
            LLMMessage(role="system", content=load_prompt(SINGLE_PROMPT)),
            user_message(text, context),
        ]
        call = for_node(llm, "single_agent").choose_tool(messages, TOOLS)
        if call is None or call.name not in TOOL_INTENTS:
            return Route(intent="unsupported")
        return Route(intent=TOOL_INTENTS[call.name], **call.arguments)

    return route
