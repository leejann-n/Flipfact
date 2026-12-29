"""(A) supervisor + 하위 에이전트 (ADR-002). LangGraph로 의도별 노드를 나눈다.

supervisor는 의도만 고른다. 인자가 필요한 recall·qa만 자기 프롬프트를 가진 하위 에이전트로 간다.
"""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict

from flipfact.agent.prompts import load_prompt
from flipfact.clients.llm import LLMClient, LLMMessage
from flipfact.router.intents import DESCRIPTIONS, INTENTS, Intent
from flipfact.router.models import Route, RouteContext, Router
from flipfact.router.prompting import for_node, user_message

SUPERVISOR_PROMPT = "router_supervisor_v3"
RECALL_PROMPT = "router_recall_v1"
QA_PROMPT = "router_qa_v1"


class IntentChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Intent


class ProductName(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_name: str


class Mentioned(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ingredients: list[str]


class _State(TypedDict):
    text: str
    context: RouteContext
    route: Route


def _system(prompt: str) -> LLMMessage:
    return LLMMessage(role="system", content=prompt)


def build_supervisor(llm: LLMClient) -> Router:
    intents = "\n".join(f"- {i}: {DESCRIPTIONS[i]}" for i in INTENTS)
    supervisor_prompt = f"{load_prompt(SUPERVISOR_PROMPT)}{intents}\n"

    def supervisor(state: _State) -> dict:
        choice = for_node(llm, "supervisor").complete_structured(
            [_system(supervisor_prompt), user_message(state["text"], state["context"])],
            IntentChoice,
        )
        return {"route": Route(intent=choice.intent)}

    def recall_agent(state: _State) -> dict:
        found = for_node(llm, "recall_agent").complete_structured(
            [_system(load_prompt(RECALL_PROMPT)), user_message(state["text"], RouteContext())],
            ProductName,
        )
        return {"route": Route(intent="recall", product_name=found.product_name)}

    def qa_agent(state: _State) -> dict:
        found = for_node(llm, "qa_agent").complete_structured(
            [_system(load_prompt(QA_PROMPT)), user_message(state["text"], state["context"])],
            Mentioned,
        )
        return {"route": Route(intent="qa", ingredients=found.ingredients)}

    def next_node(state: _State) -> str:
        return {"recall": "recall_agent", "qa": "qa_agent"}.get(state["route"].intent, END)

    graph = StateGraph(_State)
    graph.add_node("supervisor", supervisor)
    graph.add_node("recall_agent", recall_agent)
    graph.add_node("qa_agent", qa_agent)
    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges("supervisor", next_node, ["recall_agent", "qa_agent", END])
    graph.add_edge("recall_agent", END)
    graph.add_edge("qa_agent", END)
    app = graph.compile()

    def route(text: str, context: RouteContext) -> Route:
        return app.invoke({"text": text, "context": context})["route"]

    return route
