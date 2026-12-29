"""dry-run용 가짜 LLM: 실제 프롬프트를 만들게 하고 토큰만 센다. 아무것도 보내지 않는다.

정답 의도를 돌려줘 하위 에이전트 호출 수가 "맞게 분류했을 때"와 같게 한다. 정답이 없는
문장(가드·후속 질문)은 qa로 본다.
"""

from collections.abc import Mapping, Sequence

from flipfact import config
from flipfact.clients.llm import (
    LLMClient,
    LLMMessage,
    LLMUsage,
    T,
    ToolCall,
    ToolSpec,
    estimate_tokens,
)
from flipfact.observability.cost import cost_usd
from flipfact.router.prompting import UTTERANCE_HEADING
from flipfact.router.single import TOOL_INTENTS

_ARGUMENTS = {"check_recall": {"product_name": ""}, "answer_question": {"ingredients": []}}


def estimate_cost(model: str, calls: Sequence[tuple[int, int]], *, output_tokens: int) -> float:
    """호출별 (입력, 출력) 토큰에서 출력만 가정값으로 바꿔 합친다. 단가 구간은 호출마다 정한다."""
    return sum(cost_usd(model, input_tokens, output_tokens) for input_tokens, _ in calls)


class EstimatorLLM(LLMClient):
    def __init__(
        self,
        gold: Mapping[str, str],
        *,
        output_tokens: int,
        model: str = config.DEV_LLM_MODEL,
    ) -> None:
        self._gold = gold
        self._output_tokens = output_tokens
        self.model = model

    def complete(self, messages: Sequence[LLMMessage]) -> str:
        raise NotImplementedError("라우터는 complete()를 쓰지 않는다")

    def _intent(self, messages: Sequence[LLMMessage]) -> str:
        text = messages[-1].content.split(f"{UTTERANCE_HEADING}\n", 1)[1]
        return self._gold.get(text, "qa")

    def _count(self, messages: Sequence[LLMMessage], extra: int) -> None:
        text = "".join(m.content for m in messages)
        self.last_usage = LLMUsage(
            model=self.model,
            input_tokens=estimate_tokens(text) + extra,
            output_tokens=self._output_tokens,
        )

    def complete_structured(self, messages: Sequence[LLMMessage], schema: type[T]) -> T:
        self._count(messages, estimate_tokens(str(schema.model_json_schema())))
        values = {"intent": self._intent(messages), "product_name": "", "ingredients": []}
        return schema.model_validate({k: values[k] for k in schema.model_fields})

    def choose_tool(
        self, messages: Sequence[LLMMessage], tools: Sequence[ToolSpec]
    ) -> ToolCall | None:
        specs = "".join(t.model_dump_json() for t in tools)
        self._count(messages, estimate_tokens(specs) + config.TOOL_USE_SYSTEM_TOKENS)
        intent = self._intent(messages)
        for name, mapped in TOOL_INTENTS.items():
            if mapped == intent:
                return ToolCall(name=name, arguments=_ARGUMENTS.get(name, {}))
        return None
