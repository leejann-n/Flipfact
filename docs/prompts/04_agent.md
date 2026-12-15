# Phase 04 — 분석 에이전트 (LangGraph)

## 목표
`docs/ARCHITECTURE.md`의 Analyze Agent 그래프를 구현한다. 핵심은 **근거 인용 강제**와 **자기 검증 루프**다.

## 작업
1. `agent/state.py`: 그래프 상태(TypedDict 또는 Pydantic).
2. `agent/tools.py`: Phase 02·03의 함수를 도구로 감싼다 (함수 자체는 수정하지 않는다).
3. 노드: extract → normalize → check_rules → retrieve → draft_report → verify. 앞의 4개 노드는 LLM을 쓰지 않는다.
4. `draft_report`: 구조화 출력으로 `AnalysisReport`를 생성한다. 프롬프트는 `agent/prompts/draft_report_v1.md`에 둔다. 규칙: 제공된 evidence 밖의 사실은 쓰지 않는다, 모든 claim에 source_ids를 단다, violations는 빠짐없이 언급한다.
5. `verify`: (a) 결정적 검사: source_id 존재 여부, violations 누락 여부 (b) LLM 검사: claim과 evidence 내용의 일치 여부. 실패하면 피드백을 붙여 재작성(최대 2회), 이후 실패한 claim은 제거하고 uncertainty_notes에 기록.
6. 그래프 시각화 이미지(mermaid)를 `docs/`에 저장한다.
7. 테스트: FakeLLM으로 그래프 경로(통과, 재시도, 최종 제거)를 테스트한다.

## 완료 기준
- 예시 성분표 3개에 대해 근거 각주가 달린 리포트가 나온다
- 검증 노드가 실제로 잘못된 claim을 잡아낸 사례 1개를 PROGRESS에 기록
- 그래프 경로 테스트 통과

## 설명 요청
LangGraph의 상태, 노드, 조건부 엣지 개념을 처음 쓸 때 짧게 설명해줘.
