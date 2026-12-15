# Phase 07 — API + UI

## 목표
누구나 웹에서 써볼 수 있는 MVP를 만든다 (마일스톤 M2).

## 작업
### API (FastAPI)
1. `POST /analyze` (텍스트 또는 이미지 + 프로필), `GET /ingredients/{id}`, `GET /health`.
2. 요청·응답 스키마는 기존 Pydantic 모델을 재사용한다. 에러 응답 형식을 통일한다.
3. 분석은 오래 걸릴 수 있으므로 스트리밍(SSE)으로 노드 진행 상황을 보낸다.
4. API 테스트 (TestClient + FakeLLM).

### UI (Streamlit)
5. 화면: 입력(텍스트/사진 + 간단 프로필) → 진행 단계 표시 → 리포트.
6. 리포트 UI: 좋은 점 / 주의할 점 카드, 각 문장 옆 각주 번호 → 클릭하면 근거 원문과 출처 링크.
7. 매칭 실패 성분과 불확실한 매칭을 따로 보여준다 (투명성).
8. 하단에 의료 면책 문구와 데이터 기준일.

## 완료 기준
- 로컬에서 API + UI end-to-end 동작
- Streamlit Community Cloud 등에 1차 배포해서 링크 확보
- 데모 GIF 1개
