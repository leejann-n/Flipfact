# 분석 에이전트 그래프 (Phase 04)

`src/flipfact/agent/graph.py`에서 생성한 그래프다(`scripts/make_agent_graph_md.py`).

- guard·extract·normalize·check_rules·retrieve·finalize는 LLM을 쓰지 않는다(결정적 도구).
- draft_report(문장 작성)와 verify의 두 번째 단계(근거 일치 판정)만 LLM을 쓴다.
- retrieve 뒤의 점선 `finalize`는 의료 질문, 근거 없음, LLM 없음일 때 draft를 건너뛰는 경로다.
- verify 뒤의 점선 `draft_report`는 검증 실패 시 피드백을 붙여 다시 쓰는 경로다(최대 2회).

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	guard(guard)
	extract(extract)
	normalize(normalize)
	check_rules(check_rules)
	retrieve(retrieve)
	draft_report(draft_report)
	verify(verify)
	finalize(finalize)
	__end__([<p>__end__</p>]):::last
	__start__ --> guard;
	check_rules --> retrieve;
	draft_report --> verify;
	extract --> normalize;
	guard --> extract;
	normalize --> check_rules;
	retrieve -.-> draft_report;
	retrieve -.-> finalize;
	verify -.-> draft_report;
	verify -.-> finalize;
	finalize --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```
