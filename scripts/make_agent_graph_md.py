"""분석 에이전트 그래프를 mermaid로 저장한다. 실행: uv run python scripts/make_agent_graph_md.py

그래프 구조는 코드(`agent/graph.py`)에서 그대로 뽑는다. 외부 호출은 하지 않는다.
"""

from pathlib import Path

from flipfact.agent.graph import AgentDeps, build_graph

OUT = Path("docs/assets/04_agent_graph.md")
HEADER = """# 분석 에이전트 그래프 (Phase 04)

`src/flipfact/agent/graph.py`에서 생성한 그래프다(`scripts/make_agent_graph_md.py`).

- guard·extract·normalize·check_rules·retrieve·finalize는 LLM을 쓰지 않는다(결정적 도구).
- draft_report(문장 작성)와 verify의 두 번째 단계(근거 일치 판정)만 LLM을 쓴다.
- retrieve 뒤의 점선 `finalize`는 의료 질문, 근거 없음, LLM 없음일 때 draft를 건너뛰는 경로다.
- verify 뒤의 점선 `draft_report`는 검증 실패 시 피드백을 붙여 다시 쓰는 경로다(최대 2회).

```mermaid
"""


def main() -> None:
    deps = AgentDeps(normalizer=None, checker=None)  # type: ignore[arg-type]
    mermaid = build_graph(deps).get_graph().draw_mermaid()
    OUT.write_text(HEADER + mermaid.strip() + "\n```\n", encoding="utf-8", newline="\n")
    print(f"{OUT} 저장")


if __name__ == "__main__":
    main()
