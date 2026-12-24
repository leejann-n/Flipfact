# Phase 10: MCP 서버

**목표**: Claude Desktop이 FlipFact의 성분 조회·규정 검사를 도구로 부른다. 유료 LLM 호출 없음.

**설계**: `docs/DECISIONS.md` ADR-046. 사용자 승인 2026-12-24.

## 도구와 재사용

| 도구·리소스 | 그대로 호출하는 것 | 출처 | 가드 / 알레르기 |
|---|---|---|---|
| `normalize_ingredients` | `extract_tokens`, `normalize_tokens` | 성분 ID, 사전 출처와 수집일 | 가드 |
| `check_regulations` | `AnalysisService` 결정적 모드 | 규정 `source_id`, 고시 번호, 시행일, 지식 URL | 가드 / 4상태 |
| `search_ingredient_knowledge` | 정규화, `route_section`, `Retriever` | chunk id, 출처 URL | 가드 |
| `check_routine` | `WardrobeService.check` | 규칙 id, 출처 URL | 가드 / 4상태 |
| `ingredient://{id}` | `SqliteIngredientReader.get` | 규정 `source_id` | 없음 |

## 작업 단위

- [x] U0 ADR-046, 이 문서
- [x] U1 `mcp==2.3.0`을 `mcp` 그룹에 추가. `app/requirements.txt` 불변, 기존 테스트 통과
- [x] U2 응답 모델과 출처. 모든 판정 항목에 `source_id`
- [x] U3 `normalize_ingredients`, `check_regulations`, `allergy_results` 분리. 웹 서비스와 같은 결과, 4상태, 의료 질문
- [x] U4 `search_ingredient_knowledge`, `ingredient://{id}`. 불확실한 이름은 검색하지 않음, 색인이 없으면 오류
- [x] U5 `check_routine`. 서비스와 같은 결과, 입력 상한
- [x] U6 서버 조립, MCP 클라이언트 통합 테스트(가짜 데이터), 실제 데이터 stdio 1회. **첫 호출 시간을 재고** 필요하면 시작 때 미리 로딩
- [x] U7 `docs/MCP.md`(의료 가드 한계를 눈에 띄게), Claude Desktop 연결
- [x] U8 (2026-12-24 변경) 데모 GIF 대신 Claude Desktop 도구 호출 캡처 1장(`docs/assets/10_mcp_tool_call.png`). GIF는 Phase 13
- [x] U9 PROGRESS·ROADMAP, 완료 기준 점검

## 지켜야 할 것

- 도구 로직을 복제하지 않는다. 판정은 기존 함수만 한다.
- 입력을 파일·로그에 남기지 않는다. stdout에는 MCP 메시지만 쓴다.
- "안전", "문제없음"이라고 말하지 않는다. 결과가 없으면 무엇에서 찾지 못했는지 말한다.
- 테스트는 외부 호출 없음.
