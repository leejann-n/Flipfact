# Phase 10 — MCP 서버

> 2026-12-24 변경(ADR-046, 충돌하면 ADR-046이 우선): 완료 기준의 데모 GIF는 "Claude Desktop 도구 호출 캡처 1장"이고, GIF는 Phase 13으로 미룬다.

## 목표
FlipFact의 도구를 MCP 서버로 노출해서, Claude Desktop이나 다른 에이전트가 성분 조회와 규정 검사를 쓸 수 있게 한다.

## 작업
1. MCP 개념(서버, 도구, 리소스, transport)을 3~4줄로 먼저 설명해줘.
2. `mcp_server/server.py` (공식 Python SDK): 도구 `normalize_ingredients`, `check_regulations`, `search_ingredient_knowledge`, `check_routine`. 기존 함수를 재사용하고 로직은 복제하지 않는다.
3. 리소스: 성분 상세(`ingredient://{id}`).
4. 입력 검증과 에러 메시지를 정리하고, 도구 설명(description)을 LLM이 잘 고르도록 다듬는다.
5. 로컬 실행 방법과 Claude Desktop 설정 예시를 `docs/MCP.md`에 작성한다.
6. 테스트: 도구 함수 단위 테스트 + MCP 클라이언트로 호출하는 통합 테스트 1개.

## 완료 기준
- Claude Desktop에서 "이 성분표 규정 검사해줘"로 도구가 호출되는 데모 GIF
